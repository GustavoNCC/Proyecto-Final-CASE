"""Servidor central SIMULADO para probar los nodos sin el backend del Equipo 3.

Implementa el contrato de docs/CONTRATO_API.md tal como lo aceptó el Equipo 3
(respuesta del 4 dic 2026) y con las reglas de su código
(CentralServerInformationManagement, server/node_requests.py y server/events.py):
  - Decisión: usuario desconocido o null -> "not recognized", inactivo o sin
    permiso para la puerta -> "no permission", si no -> "authorized".
  - requestId se guarda como event_id: un reintento no duplica la fila.
  - Sincronización: lotes de 1 a 100, eventId UUID, occurredAt en UTC con Z; el
    mismo eventId con el mismo contenido se confirma sin duplicar; con contenido
    distinto -> EVENT_ID_CONFLICT, salvo si choca con la solicitud en línea del
    mismo nodo y puerta (respuesta tardía): entonces se confirma.
  - Listas cerradas de result y accessMethod: otro valor -> 400.
  - Con --exigir-token: el nodo se identifica por su token (no por X-Node-Id),
    401 si el token no es válido y 403 si pide una puerta que no es la suya.

Solo usa la biblioteca estándar. Ejemplos:

    python3 servidor_simulado/servidor.py                    # http://0.0.0.0:8080
    python3 servidor_simulado/servidor.py --puerto 8443 \\
        --cert certs/servidor.pem --key certs/servidor.key   # HTTPS

Página de control en http://<host>:<puerto>/ : bitácora, simular una caída y
enviar una solicitud de la app móvil.
"""
from __future__ import annotations

import argparse
import hmac
import html
import json
import re
import sqlite3
import ssl
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PUERTAS = ("EXTERIOR", "INTERIOR")
UUID_RE = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)
UTC_RE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,3}))?Z")
METODOS = ("buttons", "GUI", "facial", "mobile")
RESULTADOS = ("authorized", "no permission", "not recognized", "system error",
              "door opened", "interlock blocked", "opening failed", "no presence",
              "alarm active")       # "alarm active": agregado por el Equipo 3 el 6 dic
FISICOS = RESULTADOS[4:]          # los que solo reporta el nodo (ack de una orden)
PRESENCIA_TTL_S = 5.0             # como server/presence.py del Equipo 3


class CredencialInvalida(Exception):
    def __init__(self, estado, detalle):
        super().__init__(detalle)
        self.estado = estado


class LoteInvalido(ValueError):
    pass


class Central:
    def __init__(self, datos: dict):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.candado = threading.RLock()
        self.db.executescript("""
            CREATE TABLE users (user_id INTEGER PRIMARY KEY, identifier TEXT UNIQUE,
                                is_active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE door_permissions (user_id INTEGER, door TEXT,
                                           PRIMARY KEY (user_id, door));
            CREATE TABLE access_attempts (
                event_id TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(user_id),
                door TEXT NOT NULL, occurred_at TEXT NOT NULL, access_method TEXT NOT NULL,
                result TEXT NOT NULL, origen TEXT NOT NULL, nodo TEXT, recibido REAL NOT NULL);
        """)
        for u in datos.get("users", []):
            self.db.execute("INSERT INTO users VALUES (?, ?, ?)",
                            (u["userId"], u["identifier"], int(u.get("isActive", True))))
            for puerta in u.get("permissions", []):
                self.db.execute("INSERT INTO door_permissions VALUES (?, ?)", (u["userId"], puerta))
        self.registro_nodos = datos.get("nodes") or {
            "nodo-exterior": {"door": "EXTERIOR"}, "nodo-interior": {"door": "INTERIOR"}}
        self.nodos = {v["door"]: k for k, v in self.registro_nodos.items()}  # puerta -> nodo
        self.caido_hasta = 0.0
        self.comandos = defaultdict(list)        # nodo -> [comando]
        self.entregados = {}                     # command_id -> (nodo, comando) esperando ack
        self.respuestas_comandos = {}            # command_id -> outcome
        self.presencia = {}                      # puerta -> (presente, hora del reporte)
        self.sesiones = {}                       # token de la app -> identificador
        self.condicion = threading.Condition()

    # ---------------------------------------------------------- reglas
    def autorizar(self, identificador, puerta):
        if puerta not in PUERTAS:
            return "system error", None
        if identificador is None:
            return "not recognized", None
        fila = self.db.execute("SELECT user_id, is_active FROM users WHERE identifier = ?",
                               (identificador,)).fetchone()
        if fila is None:
            return "not recognized", None
        user_id, activo = fila
        if not activo:
            return "no permission", user_id
        permiso = self.db.execute("SELECT 1 FROM door_permissions WHERE user_id = ? AND door = ?",
                                  (user_id, puerta)).fetchone()
        return ("authorized" if permiso else "no permission"), user_id

    def solicitud(self, cuerpo, nodo):
        for campo in ("requestId", "door", "accessMethod"):
            if not isinstance(cuerpo.get(campo), str):
                raise LoteInvalido(f"{campo} es obligatorio")
        if not UUID_RE.fullmatch(cuerpo["requestId"]):
            raise LoteInvalido("requestId debe ser UUID")
        if cuerpo["accessMethod"] not in METODOS:
            raise LoteInvalido(f"accessMethod debe ser uno de {METODOS}")
        identificador = cuerpo.get("identifier")
        if identificador is not None and not isinstance(identificador, str):
            raise LoteInvalido("identifier debe ser texto o null")
        with self.candado:
            resultado, user_id = self.autorizar(identificador, cuerpo["door"])
            ahora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            # requestId como eventId: un reintento de la misma solicitud no duplica.
            self.db.execute(
                "INSERT OR IGNORE INTO access_attempts VALUES (?, ?, ?, ?, ?, ?, 'en línea', ?, ?)",
                (cuerpo["requestId"].lower(), user_id, cuerpo["door"], ahora,
                 cuerpo["accessMethod"], resultado, nodo, time.time()))
        return {"requestId": cuerpo["requestId"], "result": resultado, "userId": user_id}

    @staticmethod
    def _validar_evento(e):
        if not isinstance(e, dict):
            raise LoteInvalido("Cada evento debe ser un objeto")
        if not isinstance(e.get("eventId"), str) or not UUID_RE.fullmatch(e["eventId"]):
            raise LoteInvalido("eventId must be a UUID.")
        uid = e.get("userId")
        if uid is not None and (type(uid) is not int or uid < 1):
            raise LoteInvalido("userId must be a positive database user ID or null.")
        if e.get("door") not in PUERTAS:
            raise LoteInvalido("door must be EXTERIOR or INTERIOR.")
        if not isinstance(e.get("occurredAt"), str) or not UTC_RE.fullmatch(e["occurredAt"]):
            raise LoteInvalido("occurredAt must be an ISO 8601 UTC timestamp.")
        if e.get("accessMethod") not in METODOS:
            raise LoteInvalido(f"accessMethod must be one of {METODOS}.")
        if e.get("result") not in RESULTADOS:
            raise LoteInvalido(f"result must be one of {RESULTADOS}.")

    def sincronizar(self, eventos, nodo):
        if not isinstance(eventos, list) or not 1 <= len(eventos) <= 100:
            raise LoteInvalido("events must be an array of 1 to 100 events.")
        for e in eventos:
            self._validar_evento(e)
        if len({e["eventId"].lower() for e in eventos}) != len(eventos):
            raise LoteInvalido("Use each eventId once within a batch.")
        confirmados, fallidos = [], []
        with self.candado:
            for e in eventos:
                eid = e["eventId"].lower()
                fila = (e.get("userId"), e["door"], e["occurredAt"], e["accessMethod"], e["result"])
                if e.get("userId") is not None and self.db.execute(
                        "SELECT 1 FROM users WHERE user_id = ?", (e["userId"],)).fetchone() is None:
                    fallidos.append({"eventId": eid, "code": "UNKNOWN_USER"})
                    continue
                previo = self.db.execute(
                    "SELECT user_id, door, occurred_at, access_method, result, origen, nodo "
                    "FROM access_attempts WHERE event_id = ?", (eid,)).fetchone()
                if previo is not None and previo[5] == "en línea" and previo[6] == nodo \
                        and previo[1] == e["door"]:
                    # Respuesta tardía: el servidor ya registró esa solicitud en
                    # línea; su fila es la que vale y el evento se confirma.
                    confirmados.append(eid)
                    continue
                if previo is not None:
                    previo = previo[:5]
                if previo is None:
                    self.db.execute(
                        "INSERT INTO access_attempts VALUES (?, ?, ?, ?, ?, ?, 'sincronizado', ?, ?)",
                        (eid, *fila, nodo, time.time()))
                    confirmados.append(eid)
                elif tuple(previo) == fila:
                    confirmados.append(eid)          # ya estaba: se confirma sin duplicar
                else:
                    fallidos.append({"eventId": eid, "code": "EVENT_ID_CONFLICT"})
        return {"confirmed": confirmados, "failed": fallidos}

    def bitacora(self, limite=200):
        with self.candado:
            filas = self.db.execute(
                "SELECT a.occurred_at, a.door, a.access_method, a.result, u.identifier, a.origen, "
                "a.nodo, a.event_id FROM access_attempts a LEFT JOIN users u ON u.user_id = a.user_id "
                "ORDER BY a.recibido DESC LIMIT ?", (limite,)).fetchall()
        claves = ("occurredAt", "door", "accessMethod", "result", "identifier", "origen", "nodo", "eventId")
        return [dict(zip(claves, f)) for f in filas]

    # ------------------------------------------------ app (guía Equipo 3)
    def iniciar_sesion(self, identificador):
        """Igual que sign_in() del Equipo 3: solo pide el identificador."""
        fila = self.db.execute("SELECT is_active FROM users WHERE identifier = ?",
                               (identificador,)).fetchone()
        if not fila or not fila[0]:
            return 401, {"detail": "Unknown user." if not fila else "User is deactivated."}
        token = uuid.uuid4().hex
        self.sesiones[token] = identificador
        return 200, {"sessionToken": token}

    def acceso_movil(self, cuerpo):
        """Como /access/mobile del Equipo 3: sesión inválida = 401; si autoriza,
        deja una orden para el nodo de esa puerta."""
        puerta = cuerpo.get("door")
        if puerta not in PUERTAS or not isinstance(cuerpo.get("sessionToken"), str):
            raise LoteInvalido("sessionToken y door son obligatorios")
        identificador = self.sesiones.get(cuerpo["sessionToken"])
        if identificador is None:
            raise CredencialInvalida(401, "Sesión inválida o vencida")
        decision = self.orden_movil(identificador, puerta, cuerpo.get("requestId"))
        return {"requestId": decision["requestId"], "door": puerta, "result": decision["result"]}

    def estado_movil(self, request_id):
        """GET /access/mobile/{requestId}: la decisión o, tras el ack, el resultado físico."""
        with self.candado:
            fila = self.db.execute("SELECT door, result FROM access_attempts WHERE event_id = ? "
                                   "AND access_method = 'mobile'", (request_id.lower(),)).fetchone()
        if fila is None:
            return None
        return {"requestId": request_id, "door": fila[0], "result": fila[1]}

    def reportar_presencia(self, puerta, presente):
        self.presencia[puerta] = (bool(presente), time.time())

    def hay_presencia(self, puerta):
        presente, hora = self.presencia.get(puerta, (False, 0.0))
        return presente and time.time() - hora <= PRESENCIA_TTL_S

    # -------------------------------------------------------- comandos
    def orden_movil(self, identificador, puerta, request_id=None):
        if request_id is not None and not (isinstance(request_id, str)
                                           and UUID_RE.fullmatch(request_id)):
            raise LoteInvalido("requestId debe ser UUID")
        cuerpo = {"requestId": request_id or str(uuid.uuid4()), "door": puerta,
                  "accessMethod": "mobile", "identifier": identificador}
        decision = self.solicitud(cuerpo, "app-movil")
        if decision["result"] == "authorized":
            comando = {"commandId": str(uuid.uuid4()), "type": "open", "door": puerta,
                       "requestId": cuerpo["requestId"], "identifier": identificador,
                       "userId": decision["userId"]}
            with self.condicion:
                self.comandos[self.nodos.get(puerta, puerta)].append(comando)
                self.condicion.notify_all()
            decision["commandId"] = comando["commandId"]
        return decision

    def esperar_comandos(self, nodo, espera):
        limite = time.time() + min(espera, 30)
        with self.condicion:
            while not self.comandos[nodo] and time.time() < limite:
                self.condicion.wait(limite - time.time())
            pendientes, self.comandos[nodo] = self.comandos[nodo], []
            for comando in pendientes:
                self.entregados[comando["commandId"]] = (nodo, comando)
        return pendientes

    def confirmar_comando(self, nodo, command_id, outcome):
        """Como el ack del Equipo 3: outcome físico obligatorio; la fila del intento
        (event_id = requestId) toma ese resultado. Devuelve False si no existe."""
        if outcome not in FISICOS:
            raise LoteInvalido(f"outcome inválido: {outcome!r}. Debe ser uno de {FISICOS}.")
        with self.condicion:
            entrada = self.entregados.get(command_id)
            if entrada is None or entrada[0] != nodo:
                return False
            del self.entregados[command_id]
        with self.candado:
            self.db.execute("UPDATE access_attempts SET result = ? WHERE event_id = ?",
                            (outcome, entrada[1]["requestId"].lower()))
        self.respuestas_comandos[command_id] = outcome
        return True


class Manejador(BaseHTTPRequestHandler):
    server_version = "ServidorCentralSimulado/1.0"
    central: Central = None
    exigir_token: bool = False

    def log_message(self, formato, *args):
        print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} {formato % args}", flush=True)

    def _json(self, estado, datos):
        cuerpo = json.dumps(datos, ensure_ascii=False).encode()
        try:
            self.send_response(estado)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)
        except (BrokenPipeError, ConnectionResetError):
            # El nodo se cerró (Ctrl+C) mientras esperaba órdenes: no es un error.
            self.close_connection = True

    def _cuerpo(self):
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > 1_000_000:
            raise LoteInvalido("Cuerpo demasiado grande")
        texto = self.rfile.read(largo).decode() if largo else "{}"
        try:
            return json.loads(texto)
        except json.JSONDecodeError:
            raise LoteInvalido("JSON inválido") from None

    def _autenticar(self):
        """Devuelve el id del nodo. Con --exigir-token sale del token (como hará el
        backend del Equipo 3), no de X-Node-Id. Lanza CredencialInvalida."""
        if time.time() < self.central.caido_hasta:
            raise CredencialInvalida(503, "Servidor en caída simulada")
        cabecera = self.headers.get("X-Node-Id")
        if not self.exigir_token:
            return cabecera
        auth = self.headers.get("Authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        nodo = next((n for n, v in self.central.registro_nodos.items()
                     if token and hmac.compare_digest(v.get("token", ""), token)), None)
        if nodo is None:
            raise CredencialInvalida(401, "Token de nodo inválido")
        if cabecera and cabecera != nodo:
            raise CredencialInvalida(403, "X-Node-Id no coincide con la credencial")
        return nodo

    def _puerta_propia(self, nodo, puerta):
        if self.exigir_token and self.central.registro_nodos[nodo]["door"] != puerta:
            raise CredencialInvalida(403, f"{nodo} no puede operar la puerta {puerta}")

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            return self._pagina()
        if url.path == "/simulador/bitacora":
            return self._json(200, self.central.bitacora())
        try:
            # --- Rutas de la app (Equipo 4), sin token de nodo ---
            if time.time() < self.central.caido_hasta:
                raise CredencialInvalida(503, "Servidor en caída simulada")
            if url.path == "/presence":
                puerta = parse_qs(url.query).get("door", [""])[0]
                if puerta not in PUERTAS:
                    return self._json(422, {"detail": "door debe ser EXTERIOR o INTERIOR."})
                return self._json(200, {"door": puerta, "present": self.central.hay_presencia(puerta)})
            m = re.fullmatch(r"/access/mobile/([\w-]+)", url.path)
            if m:
                estado = self.central.estado_movil(m[1])
                if estado is None:
                    return self._json(404, {"detail": "requestId desconocido."})
                return self._json(200, estado)
            nodo = self._autenticar()
            if url.path == "/api/v1/health":
                return self._json(200, {"status": "ok"})
            if url.path == "/openapi.json":  # como FastAPI (API de la guía)
                return self._json(200, {"openapi": "3.1.0", "paths": {
                    "/access/node": {}, "/auth/login": {}, "/access/mobile": {}}})
            m = re.fullmatch(r"/api/v1/nodes/([\w.-]+)/commands", url.path)
            if m:
                if self.exigir_token and m[1] != nodo:
                    raise CredencialInvalida(403, "Solo se pueden leer las órdenes propias")
                espera = float(parse_qs(url.query).get("wait", ["0"])[0] or 0)
                return self._json(200, {"commands": self.central.esperar_comandos(m[1], espera)})
            self._json(404, {"detail": "Not Found"})
        except CredencialInvalida as error:
            self._json(error.estado, {"detail": str(error)})

    def do_POST(self):
        url = urlparse(self.path)
        try:
            cuerpo = self._cuerpo()
            if url.path == "/simulador/caida":
                segundos = float(cuerpo.get("segundos", 30))
                self.central.caido_hasta = time.time() + segundos
                return self._json(200, {"caido_por_s": segundos})
            if url.path == "/simulador/app":
                return self._json(200, self.central.orden_movil(
                    cuerpo.get("identifier"), cuerpo.get("door", "EXTERIOR")))
            # --- Rutas de la app (Equipo 4), sin token de nodo ---
            if time.time() < self.central.caido_hasta:
                raise CredencialInvalida(503, "Servidor en caída simulada")
            if url.path == "/auth/login":
                return self._json(*self.central.iniciar_sesion(cuerpo.get("identifier")))
            if url.path == "/auth/logout":
                self.central.sesiones.pop(cuerpo.get("sessionToken"), None)
                return self._json(200, {"status": "ok"})
            if url.path == "/access/mobile":
                return self._json(200, self.central.acceso_movil(cuerpo))
            nodo = self._autenticar()
            # --- Rutas de la Guía de Integración del Equipo 3 (api.py) ---
            if url.path == "/access/node":
                puerta = cuerpo.get("door")
                if puerta not in PUERTAS or not isinstance(cuerpo.get("accessMethod"), str):
                    raise LoteInvalido("door y accessMethod son obligatorios")
                decision = self.central.solicitud({**cuerpo, "requestId": str(uuid.uuid4())},
                                                  nodo)
                return self._json(200, {"door": puerta, "result": decision["result"]})
            if url.path == "/api/v1/access-requests":
                if self.exigir_token and cuerpo.get("nodeId") not in (None, nodo):
                    raise CredencialInvalida(403, "nodeId no coincide con la credencial")
                self._puerta_propia(nodo, cuerpo.get("door"))
                return self._json(200, self.central.solicitud(cuerpo, nodo))
            if url.path == "/api/v1/events/sync":
                eventos = cuerpo.get("events")
                if isinstance(eventos, list):
                    for e in eventos:
                        if isinstance(e, dict):
                            self._puerta_propia(nodo, e.get("door"))
                return self._json(200, self.central.sincronizar(eventos, nodo))
            m = re.fullmatch(r"/api/v1/nodes/([\w.-]+)/commands/([\w-]+)/ack", url.path)
            if m:
                if self.exigir_token and m[1] != nodo:
                    raise CredencialInvalida(403, "Solo se pueden confirmar órdenes propias")
                if not self.central.confirmar_comando(m[1], m[2], cuerpo.get("outcome")):
                    return self._json(404, {"detail": "commandId desconocido o ya confirmado."})
                print(f"[COMANDO] {m[1]} confirmó {m[2]}: {cuerpo.get('outcome')}", flush=True)
                return self._json(200, {"status": "ok"})
            m = re.fullmatch(r"/api/v1/nodes/([\w.-]+)/presence", url.path)
            if m:
                if self.exigir_token and m[1] != nodo:
                    raise CredencialInvalida(403, "node_id de la ruta no coincide con el token.")
                self._puerta_propia(nodo or m[1], cuerpo.get("door"))
                if cuerpo.get("door") not in PUERTAS or not isinstance(cuerpo.get("present"), bool):
                    raise LoteInvalido("door y present (booleano) son obligatorios")
                self.central.reportar_presencia(cuerpo["door"], cuerpo["present"])
                return self._json(200, {"status": "ok"})
            self._json(404, {"detail": "Not Found"})
        except LoteInvalido as error:
            self._json(400, {"detail": str(error)})
        except CredencialInvalida as error:
            self._json(error.estado, {"detail": str(error)})

    def _pagina(self):
        filas = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(r[k] if r[k] is not None else '—'))}</td>"
                             for k in ("occurredAt", "door", "accessMethod", "result", "identifier",
                                       "origen", "nodo")) + "</tr>"
            for r in self.central.bitacora(100))
        caido = max(0, int(self.central.caido_hasta - time.time()))
        pagina = f"""<!doctype html><html lang="es"><meta charset="utf-8">
<meta http-equiv="refresh" content="3"><title>Servidor central simulado</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;color:#16263d}}
table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border-bottom:1px solid #ddd;padding:4px 8px;text-align:left}}
th{{background:#1f3a5f;color:#fff}}.caja{{display:inline-block;margin:0 16px 16px 0;padding:10px 14px;background:#eef3f8;border-radius:8px}}</style>
<h2>Servidor central simulado</h2>
<div class="caja">Estado: <b>{'CAÍDA SIMULADA (' + str(caido) + ' s)' if caido else 'en línea'}</b></div>
<form class="caja" onsubmit="fetch('/simulador/caida',{{method:'POST',body:JSON.stringify({{segundos:+this.s.value}})}});return false">
Simular caída <input name="s" value="30" size="3"> s <button>Aplicar</button></form>
<form class="caja" onsubmit="fetch('/simulador/app',{{method:'POST',body:JSON.stringify({{identifier:this.i.value,door:this.d.value}})}}).then(r=>r.json()).then(j=>alert(JSON.stringify(j)));return false">
App móvil: identificador <input name="i" value="1111" size="5">
<select name="d"><option>EXTERIOR</option><option>INTERIOR</option></select> <button>Solicitar</button></form>
<table><tr><th>Hora (UTC)</th><th>Puerta</th><th>Método</th><th>Resultado</th><th>Usuario</th><th>Origen</th><th>Nodo</th></tr>{filas}</table>"""
        cuerpo = pagina.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)


def crear_servidor(host="0.0.0.0", puerto=8080, datos=None, cert=None, key=None,
                   exigir_token=False, ca_clientes=None):
    datos = datos or json.loads((Path(__file__).parent / "datos_ejemplo.json").read_text())
    central = Central(datos)
    manejador = type("ManejadorConfigurado", (Manejador,),
                     {"central": central, "exigir_token": exigir_token})
    servidor = ThreadingHTTPServer((host, puerto), manejador)
    servidor.daemon_threads = True
    if cert:
        contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        contexto.load_cert_chain(cert, key)
        if ca_clientes:  # TLS mutuo: solo nodos con certificado de la CA del laboratorio
            contexto.verify_mode = ssl.CERT_REQUIRED
            contexto.load_verify_locations(ca_clientes)
        servidor.socket = contexto.wrap_socket(servidor.socket, server_side=True)
    servidor.central = central
    return servidor


def main():
    p = argparse.ArgumentParser(description="Servidor central simulado (Equipo 2)")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--puerto", type=int, default=8080)
    p.add_argument("--datos", help="JSON de usuarios (por omisión datos_ejemplo.json)")
    p.add_argument("--cert", help="Certificado PEM para HTTPS")
    p.add_argument("--key", help="Clave privada PEM para HTTPS")
    p.add_argument("--ca-clientes", help="CA para exigir certificado cliente a los nodos (TLS mutuo)")
    p.add_argument("--exigir-token", action="store_true",
                   help="Identificar a cada nodo por su token (ver nodes en el JSON de datos)")
    a = p.parse_args()
    datos = json.loads(Path(a.datos).read_text()) if a.datos else None
    servidor = crear_servidor(a.host, a.puerto, datos, a.cert, a.key, a.exigir_token,
                              a.ca_clientes)
    esquema = "https" if a.cert else "http"
    print(f"Servidor central simulado en {esquema}://{a.host}:{a.puerto}/  (Ctrl+C para salir)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
