"""Servicio central del nodo: decide accesos, guarda eventos y sincroniza.

Flujo de una solicitud (lo llama access_logic.py, igual para los 4 medios):

    1. La identidad ya se verificó en el nodo (clave, rostro o sesión de la
       app) con la base local del prototipo. Llega el identificador del
       usuario o None si no se reconoció.
    2. Se pide la decisión al servidor central: POST /api/v1/access-requests.
       El servidor decide con sus permisos por puerta y registra el intento.
    3. Si el servidor no responde en servidor.tiempo_espera_s, se decide sin
       conexión según [sin_conexion] y el intento se guarda en la bandeja.
    4. Lo que pasó físicamente con la puerta se reporta como otro evento.

Hilos en segundo plano:
    sincronizador  envía la bandeja (lotes de hasta 100, formato del Equipo 3)
    comandos       (opcional) recibe órdenes del servidor para la app
"""
from __future__ import annotations

import logging
import queue
import random
import threading
import time
import uuid
from datetime import datetime, timezone

from . import config as config_mod
from .almacen import Almacen
from .cliente_central import (
    ClienteCentral,
    ErrorCredencial,
    ErrorSolicitud,
    ServidorNoDisponible,
)
from .vocabulario import (
    RESULTADO_PUERTA_A_CENTRAL,
    metodo_central,
    resultado_central,
    resultado_interno,
)

log = logging.getLogger("nodo")

# Códigos de synchronize_events() que no se arreglan reintentando.
CODIGOS_PERMANENTES = {"EVENT_ID_CONFLICT", "UNKNOWN_USER", "UNKNOWN_DOOR", "INVALID_EVENT"}


def ahora_utc() -> str:
    """Formato aceptado por el Equipo 3: 2026-12-04T18:30:05.123Z"""
    t = datetime.now(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


class NodoAcceso:
    def __init__(self, config: config_mod.ConfigNodo, cliente=None, almacen=None):
        self.config = config
        self.puerta = config.nodo.puerta
        self.cliente = cliente or ClienteCentral(config.servidor, config.nodo.id)
        self.almacen = almacen or Almacen(config.carpeta_datos / f"{config.nodo.id}.sqlite3")
        # (método, identificador) de la última decisión, para reportar después
        # lo que pasó con la puerta.
        self.ultima_solicitud: tuple[str, str | None] | None = None
        self.comandos: "queue.Queue[dict]" = queue.Queue()
        self.en_linea: bool | None = None       # None = aún no se sabe
        self._ultimo_contacto = 0.0
        self._detener = threading.Event()
        self._despertar = threading.Event()
        self._hilos: list[threading.Thread] = []
        self._fallos_seguidos = 0

    # ================================================================ estado
    def _marcar(self, en_linea: bool):
        if en_linea != self.en_linea:
            log.warning("[SERVIDOR] %s", "En línea" if en_linea else
                        "Sin conexión: se decide con la caché local")
        volvio = en_linea and self.en_linea is not True   # volvió, o primer contacto
        self.en_linea = en_linea
        if en_linea:
            self._ultimo_contacto = time.time()
        if volvio:
            # Al volver el servidor se manda la bandeja completa de inmediato,
            # sin esperar el reintento escalonado de cada evento.
            self._fallos_seguidos = 0
            if self.almacen.reanudar():
                self._despertar.set()

    def estado(self) -> dict:
        return {
            "nodo": self.config.nodo.id,
            "puerta": self.puerta,
            "en_linea": self.en_linea,
            "eventos_pendientes": self.almacen.pendientes(),
            "eventos_rechazados": len(self.almacen.rechazados()),
            # El interbloqueo físico es del Equipo 1 (equipo1/interbloqueo.py).
            "interbloqueo": "Equipo 1 (antecámara)",
        }

    # ============================================================= decisión
    def decidir(self, metodo: str, identificador: str | None,
                permiso_rol_local: bool | None = None) -> str:
        """Devuelve uno de los 4 resultados internos del prototipo.

        metodo: "botones", "interfaz_grafica", "facial" o "app_movil".
        identificador: usuario verificado en el nodo, o None si no se reconoció.
        permiso_rol_local: permiso_apertura del rol en la base local; solo se
        usa sin conexión y si la configuración lo permite.
        """
        metodo_c = metodo_central(metodo)
        self.ultima_solicitud = (metodo, identificador)
        request_id = str(uuid.uuid4())
        momento = ahora_utc()
        try:
            decision = self.cliente.autorizar(request_id, self.puerta, metodo_c, identificador)
        except ServidorNoDisponible as error:
            log.info("[SERVIDOR] Sin respuesta (%s)", error)
            self._marcar(False)
            resultado, user_id = self._decidir_sin_conexion(identificador, permiso_rol_local)
            self._encolar(request_id, momento, metodo_c, resultado_central(resultado), user_id)
            self._historial(metodo, identificador, resultado, False, "sin conexión")
            return resultado
        except ErrorCredencial as error:
            # Token/certificado rechazado o puerta ajena (401/403). No se abre;
            # el intento espera en la bandeja hasta que se corrija la credencial.
            log.error("[SERVIDOR] Credencial del nodo rechazada (%s). Revisar [servidor] "
                      "token / certificado_cliente y que la puerta del nodo sea la correcta.",
                      error)
            self._marcar(True)
            self._encolar(request_id, momento, metodo_c, "system error",
                          self._user_id(identificador))
            self._historial(metodo, identificador, "error_sistema", True,
                            "credencial del nodo rechazada")
            return "error_sistema"
        except ErrorSolicitud as error:
            # El servidor respondió pero rechazó la solicitud: no se abre y el
            # intento queda en la bandeja para que conste en la bitácora.
            log.error("[SERVIDOR] Solicitud rechazada: %s", error)
            self._marcar(True)
            self._encolar(request_id, momento, metodo_c, "system error",
                          self._user_id(identificador))
            self._historial(metodo, identificador, "error_sistema", True,
                            "solicitud rechazada")
            return "error_sistema"

        self._marcar(True)
        resultado = resultado_interno(decision.result)
        if identificador:
            self.almacen.guardar_decision(identificador, self.puerta, decision.result,
                                          decision.user_id)
        log.info("[SERVIDOR] %s %s -> %s", metodo_c, identificador or "-", decision.result)
        self._historial(metodo, identificador, resultado, True)
        return resultado

    def _historial(self, metodo, identificador, resultado, en_linea, detalle=None,
                   tipo="acceso"):
        """Historial local para la pantalla de administración. Nunca interrumpe
        una decisión de acceso."""
        try:
            self.almacen.registrar_historial(tipo, metodo, identificador, resultado,
                                             detalle, en_linea)
        except Exception as error:
            log.warning("[HISTORIAL] No se guardó: %s", error)

    def registrar_decision_local(self, metodo: str, identificador: str | None,
                                 resultado: str) -> None:
        """Un rechazo decidido en el nodo sin preguntar al servidor (p. ej. rol
        equivocado en la pantalla). Se manda como evento para la bitácora."""
        self.ultima_solicitud = (metodo, identificador)
        self._encolar(str(uuid.uuid4()), ahora_utc(), metodo_central(metodo),
                      resultado_central(resultado), self._user_id(identificador))
        self._historial(metodo, identificador, resultado, None, "decidido en el nodo")

    def _decidir_sin_conexion(self, identificador, permiso_rol_local):
        conf = self.config.sin_conexion
        if identificador is None:
            return "no_reconocido", None
        user_id = self._user_id(identificador)
        if conf.politica == "denegar":
            log.warning("[SIN CONEXIÓN] Política 'denegar' en puerta %s", self.puerta)
            return "error_sistema", user_id
        guardada = self.almacen.decision_guardada(
            identificador, self.puerta, conf.vigencia_cache_horas * 3600)
        if guardada is not None:
            log.warning("[SIN CONEXIÓN] Decisión guardada para %s: %s",
                        identificador, guardada["result"])
            return resultado_interno(guardada["result"]), guardada["userId"] or user_id
        if conf.usar_permiso_rol_local and permiso_rol_local is not None:
            log.warning("[SIN CONEXIÓN] Sin caché para %s; permiso del rol local", identificador)
            return ("autorizado" if permiso_rol_local else "sin_permiso"), user_id
        return "error_sistema", user_id

    def _user_id(self, identificador):
        return self.almacen.user_id_central(identificador) if identificador else None

    def _encolar(self, event_id, momento, metodo_c, resultado_c, user_id):
        self.almacen.encolar({
            "eventId": event_id,
            "userId": user_id,
            "door": self.puerta,
            "occurredAt": momento,
            "accessMethod": metodo_c,
            "result": resultado_c,
        })
        self._despertar.set()

    # ======================================================= puerta física
    def reportar_puerta(self, resultado_puerta: str, metodo: str | None = None,
                        identificador: str | None = None) -> None:
        """resultado_puerta: abierta, bloqueada_interbloqueo, falla_apertura,
        sin_presencia. Sin método se usa la última solicitud decidida."""
        if metodo is None and self.ultima_solicitud is not None:
            metodo, identificador = self.ultima_solicitud
        self._historial(metodo, identificador, resultado_puerta, None, tipo="puerta")
        if not self.config.sincronizacion.reportar_resultado_puerta:
            return
        if metodo is None:
            return
        self._encolar(str(uuid.uuid4()), ahora_utc(), metodo_central(metodo),
                      RESULTADO_PUERTA_A_CENTRAL[resultado_puerta],
                      self._user_id(identificador))

    # ======================================================== sincronizador
    def sincronizar_una_vez(self) -> dict:
        """Envía un lote. Devuelve un resumen (útil para pruebas y diagnóstico)."""
        conf = self.config.sincronizacion
        if not getattr(self.cliente, "sincroniza", True):
            if self.almacen.pendientes() and not getattr(self, "_aviso_sin_ruta", False):
                log.warning("[SINCRONIZACIÓN] El servidor (API 'guia') no tiene ruta para "
                            "eventos: quedan en la bandeja hasta que exista.")
                self._aviso_sin_ruta = True
            return {"enviados": 0, "confirmados": 0, "rechazados": 0}
        lote = self.almacen.tomar_lote(conf.lote_maximo)
        if not lote:
            return {"enviados": 0, "confirmados": 0, "rechazados": 0}
        ids = [e["eventId"] for e in lote]
        try:
            respuesta = self.cliente.sincronizar(lote)
        except ErrorCredencial as error:
            # Configuración del nodo: se conservan todos los eventos.
            log.error("[SINCRONIZACIÓN] Credencial rechazada (%s); %d evento(s) en espera",
                      error, len(lote))
            self._fallos_seguidos += 1
            self.almacen.posponer(ids, self._espera_reintento(), str(error))
            return {"enviados": len(lote), "confirmados": 0, "rechazados": 0, "error": str(error)}
        except ServidorNoDisponible as error:
            self._marcar(False)
            self._fallos_seguidos += 1
            espera = self._espera_reintento(lote)
            self.almacen.posponer(ids, espera, str(error))
            return {"enviados": len(lote), "confirmados": 0, "rechazados": 0, "error": str(error)}
        except ErrorSolicitud as error:
            self._marcar(True)
            if len(lote) > 1:
                # Un evento inválido no debe frenar a los demás: uno por uno.
                resumen = {"enviados": 0, "confirmados": 0, "rechazados": 0}
                for evento in lote:
                    parcial = self._enviar_individual(evento)
                    for k in resumen:
                        resumen[k] += parcial[k]
                return resumen
            self.almacen.rechazar(ids[0], "INVALID_EVENT")
            log.error("[SINCRONIZACIÓN] Evento %s rechazado: %s", ids[0], error)
            return {"enviados": 1, "confirmados": 0, "rechazados": 1}

        self._marcar(True)
        self._fallos_seguidos = 0
        confirmados = [i for i in respuesta["confirmed"] if i in ids]
        self.almacen.confirmar(confirmados)
        rechazados = 0
        temporales = []
        for fallo in respuesta["failed"]:
            event_id = str(fallo.get("eventId", "")).lower()
            codigo = str(fallo.get("code", "UNKNOWN"))
            if event_id not in ids:
                continue
            if codigo in CODIGOS_PERMANENTES:
                self.almacen.rechazar(event_id, codigo)
                rechazados += 1
                log.error("[SINCRONIZACIÓN] %s rechazado por el servidor: %s", event_id, codigo)
            else:
                temporales.append(event_id)
        # Lo que no vino ni confirmado ni fallido se reintenta.
        resueltos = set(confirmados) | {str(f.get("eventId", "")).lower() for f in respuesta["failed"]}
        temporales += [i for i in ids if i not in resueltos]
        if temporales:
            self.almacen.posponer(temporales, self._espera_reintento(lote), "sin confirmación")
        if confirmados:
            log.info("[SINCRONIZACIÓN] %d evento(s) confirmados", len(confirmados))
        return {"enviados": len(lote), "confirmados": len(confirmados), "rechazados": rechazados}

    def _enviar_individual(self, evento):
        try:
            respuesta = self.cliente.sincronizar([evento])
        except ErrorCredencial as error:
            self.almacen.posponer([evento["eventId"]], self._espera_reintento(), str(error))
            return {"enviados": 1, "confirmados": 0, "rechazados": 0}
        except ErrorSolicitud:
            self.almacen.rechazar(evento["eventId"], "INVALID_EVENT")
            return {"enviados": 1, "confirmados": 0, "rechazados": 1}
        except ServidorNoDisponible as error:
            self.almacen.posponer([evento["eventId"]], self._espera_reintento([evento]), str(error))
            return {"enviados": 1, "confirmados": 0, "rechazados": 0}
        ok = evento["eventId"] in respuesta["confirmed"]
        if ok:
            self.almacen.confirmar([evento["eventId"]])
            return {"enviados": 1, "confirmados": 1, "rechazados": 0}
        codigo = next((f.get("code") for f in respuesta["failed"]
                       if str(f.get("eventId", "")).lower() == evento["eventId"]), "UNKNOWN")
        if codigo in CODIGOS_PERMANENTES:
            self.almacen.rechazar(evento["eventId"], codigo)
            return {"enviados": 1, "confirmados": 0, "rechazados": 1}
        self.almacen.posponer([evento["eventId"]], self._espera_reintento([evento]), codigo)
        return {"enviados": 1, "confirmados": 0, "rechazados": 0}

    def _espera_reintento(self, _lote=None) -> float:
        conf = self.config.sincronizacion
        # Crece al doble con cada falla seguida, con algo de azar para que los
        # dos nodos no reintenten exactamente al mismo tiempo.
        base = min(conf.reintento_maximo_s,
                   conf.intervalo_s * (2 ** min(self._fallos_seguidos, 6)))
        return base * random.uniform(0.8, 1.2)

    def _ciclo_sincronizacion(self):
        conf = self.config
        while not self._detener.is_set():
            try:
                resumen = self.sincronizar_una_vez()
                if resumen["enviados"] == 0 and (
                        time.time() - self._ultimo_contacto > conf.servidor.intervalo_latido_s):
                    try:
                        self._marcar(self.cliente.salud())
                    except (ServidorNoDisponible, ErrorSolicitud):
                        self._marcar(False)
                        self._ultimo_contacto = time.time()  # no saturar con latidos
            except Exception:
                log.exception("[SINCRONIZACIÓN] Error inesperado")
            self._despertar.wait(conf.sincronizacion.intervalo_s)
            self._despertar.clear()

    # ============================================================= comandos
    def _ciclo_comandos(self):
        espera = 1.0
        while not self._detener.is_set():
            try:
                for comando in self.cliente.esperar_comandos(self.config.comandos.espera_larga_s):
                    comando["_recibido"] = time.monotonic()   # ver access_flow
                    self.comandos.put(comando)
                espera = 1.0
                self._marcar(True)
            except (ServidorNoDisponible, ErrorSolicitud) as error:
                log.debug("[COMANDOS] %s", error)
                self._detener.wait(espera)
                espera = min(espera * 2, 30.0)
            except Exception:
                log.exception("[COMANDOS] Error inesperado")
                self._detener.wait(5)

    def confirmar_comando(self, command_id: str, resultado_puerta: str) -> bool:
        """Ack de una orden de la app con el resultado físico. El servidor lo
        guarda en la misma fila del intento (requestId), así que la app lo ve de
        inmediato. Devuelve False si no se pudo; entonces quien llama lo manda
        como evento normal para que no se pierda."""
        try:
            self.cliente.confirmar_comando(command_id, RESULTADO_PUERTA_A_CENTRAL.get(
                resultado_puerta, resultado_puerta))
            return True
        except (ServidorNoDisponible, ErrorSolicitud) as error:
            log.warning("[COMANDOS] No se pudo confirmar %s: %s", command_id, error)
            return False

    # ============================================================ presencia
    def _ciclo_presencia(self):
        """Reporta el PIR al servidor cada intervalo_s y en cuanto cambia."""
        conf = self.config.presencia
        ultimo, enviado_en, avisado = None, 0.0, False
        while not self._detener.is_set():
            fuente = _fuente_presencia
            valor = None
            if fuente is not None:
                try:
                    valor = fuente()
                except Exception:
                    log.debug("[PRESENCIA] No se pudo leer el PIR", exc_info=True)
            if valor is not None:
                valor = bool(valor)
                ahora = time.monotonic()
                if valor != ultimo or ahora - enviado_en >= conf.intervalo_s:
                    try:
                        self.cliente.reportar_presencia(self.puerta, valor)
                        ultimo, enviado_en, avisado = valor, ahora, False
                    except (ServidorNoDisponible, ErrorSolicitud) as error:
                        if not avisado:
                            log.warning("[PRESENCIA] %s: no se pudo reportar (%s)",
                                        self.config.nodo.id, error)
                            avisado = True
                        ultimo = None   # al volver, se manda de inmediato
                        self._detener.wait(conf.intervalo_s)
                        continue
            self._detener.wait(0.25)

    # ============================================================== ciclo de vida
    def iniciar(self):
        if self._hilos:
            return
        hilos = [("sincronizador", self._ciclo_sincronizacion)]
        if self.config.comandos.habilitado:
            hilos.append(("comandos", self._ciclo_comandos))
        if self.config.presencia.reportar and getattr(self.cliente, "reporta_presencia", False):
            hilos.append(("presencia", self._ciclo_presencia))
        for nombre, objetivo in hilos:
            hilo = threading.Thread(target=objetivo, name=f"nodo-{nombre}", daemon=True)
            hilo.start()
            self._hilos.append(hilo)
        log.info("[NODO] %s (%s) usando %s", self.config.nodo.id, self.puerta,
                 self.config.servidor.url)
        if not self.config.servidor.token and self.config.servidor.token_archivo:
            log.warning("[SERVIDOR] Falta el token de %s (%s). Correr "
                        "./despliegue/configurar_servidor.sh; mientras, el servidor "
                        "rechaza al nodo (401).", self.config.nodo.id,
                        self.config.servidor.token_archivo)

    def detener(self, tiempo_s: float = 3.0):
        self._detener.set()
        self._despertar.set()
        for hilo in self._hilos:
            hilo.join(tiempo_s)
        self._hilos.clear()


# ====================================================== nodos del proceso
# Una sola Raspberry para las dos puertas: hay dos nodos lógicos (uno por
# puerta) y uno de ellos está ACTIVO: el de la puerta que eligió la persona
# (primer botón del ciclo, selector de la pantalla o la puerta que pide la app).
# access_logic.py siempre usa obtener(), así que no necesita saber cuántos hay.
_nodos: dict[str, NodoAcceso] = {}
_activa: str | None = None
_candado = threading.Lock()
# Quién sabe si hay presencia (access_flow: el PIR con su ventana de 10 s). Con
# una sola Raspberry y un solo PIR, las dos puertas reportan el mismo valor.
_fuente_presencia = None


def establecer_fuente_presencia(funcion) -> None:
    """funcion() -> True | False | None (None = aún no se sabe, no se reporta)."""
    global _fuente_presencia
    _fuente_presencia = funcion


def obtener() -> NodoAcceso:
    """Nodo activo; si no hay ninguno, lo crea con la configuración del proceso."""
    global _activa
    with _candado:
        if not _nodos:
            nodo = NodoAcceso(config_mod.actual())
            _nodos[nodo.puerta] = nodo
            _activa = nodo.puerta
        return _nodos[_activa]


def activo() -> NodoAcceso | None:
    """El nodo activo si ya existe; no crea uno nuevo."""
    return _nodos.get(_activa) if _activa else None


def todos() -> list[NodoAcceso]:
    return list(_nodos.values())


def puerta_activa() -> str | None:
    return _activa


def establecer(nodo: "NodoAcceso | list[NodoAcceso] | None",
               activa: str | None = None) -> None:
    """Registra el nodo (o los dos nodos) del proceso."""
    global _activa
    with _candado:
        _nodos.clear()
        if nodo is None:
            _activa = None
            return
        lista = nodo if isinstance(nodo, list) else [nodo]
        for n in lista:
            _nodos[n.puerta] = n
        _activa = activa or lista[0].puerta


def cambiar_activa(puerta: str) -> NodoAcceso:
    global _activa
    with _candado:
        if puerta not in _nodos:
            raise ValueError(f"No hay nodo para la puerta {puerta}")
        _activa = puerta
        return _nodos[puerta]
