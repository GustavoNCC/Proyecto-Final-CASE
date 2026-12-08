"""Cliente HTTP(S) del servidor central (Equipo 3).

Solo usa la biblioteca estándar (urllib + ssl) para que la Raspberry no
necesite paquetes extra. El contrato está documentado en docs/CONTRATO_API.md;
los nombres de campos siguen los del Equipo 3 (camelCase, eventId,
occurredAt, accessMethod, door, result, userId).

Toda falla de red, tiempo de espera, HTTP 5xx o respuesta ilegible se
convierte en ServidorNoDisponible: quien llama decide sin conexión.
Un HTTP 4xx es ErrorSolicitud: el servidor respondió pero rechazó los datos,
así que reintentar lo mismo no sirve.
"""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import SeccionServidor

AGENTE = "nodo-acceso/2.0"


class ServidorNoDisponible(Exception):
    """No hubo respuesta útil del servidor (red, tiempo, 5xx)."""


class ErrorSolicitud(Exception):
    """El servidor respondió 4xx: los datos enviados no son válidos."""

    def __init__(self, estado: int, detalle: str):
        super().__init__(f"HTTP {estado}: {detalle}")
        self.estado = estado
        self.detalle = detalle


class ErrorCredencial(ErrorSolicitud):
    """401/403: el servidor no acepta la credencial del nodo (token o
    certificado) o la puerta no corresponde a este nodo. Es un problema de
    configuración: los eventos NO se descartan, esperan a que se corrija."""


@dataclass
class DecisionCentral:
    request_id: str
    result: str              # vocabulario central ("authorized", ...)
    user_id: int | None


class ClienteCentral:
    def __init__(self, config: SeccionServidor, nodo_id: str):
        self._config = config
        self._nodo_id = nodo_id
        self._contexto = self._crear_contexto(config)
        self.api = config.api

    @property
    def sincroniza(self) -> bool:
        """La API de la guía del Equipo 3 no tiene ruta para eventos."""
        return self.api == "contrato"

    @staticmethod
    def _crear_contexto(config: SeccionServidor):
        if not config.url.startswith("https://"):
            return None
        from pathlib import Path
        for nombre, ruta in (("ca", config.ca), ("certificado_cliente", config.certificado_cliente),
                             ("clave_cliente", config.clave_cliente)):
            if ruta and not Path(ruta).is_file():
                consejo = ("./despliegue/configurar_servidor.sh (copia la CA del servidor y "
                           "guarda los tokens)" if Path(ruta).name == "servidor-ca.pem"
                           else "despliegue/generar_certificados.sh")
                raise ValueError(
                    f"[servidor] {nombre}: no existe {ruta}. Correr {consejo} o corregir "
                    "la ruta. Para probar sin el servidor real: "
                    "./despliegue/pruebas_raspberry.sh nodo (usa config/prueba-*.toml).")
        contexto = ssl.create_default_context(cafile=config.ca or None)
        contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        if config.certificado_cliente:
            contexto.load_cert_chain(config.certificado_cliente, config.clave_cliente)
        return contexto

    # ---------------------------------------------------------------- base
    def _solicitar(self, metodo: str, ruta: str, cuerpo=None, tiempo=None):
        datos = None
        cabeceras = {"Accept": "application/json", "User-Agent": AGENTE,
                     "X-Node-Id": self._nodo_id}
        if self._config.token:
            cabeceras["Authorization"] = f"Bearer {self._config.token}"
        if cuerpo is not None:
            datos = json.dumps(cuerpo, ensure_ascii=False, separators=(",", ":")).encode()
            cabeceras["Content-Type"] = "application/json"
        peticion = urllib.request.Request(
            self._config.url + ruta, data=datos, headers=cabeceras, method=metodo
        )
        try:
            with urllib.request.urlopen(
                peticion,
                timeout=tiempo or self._config.tiempo_espera_s,
                context=self._contexto,
            ) as respuesta:
                texto = respuesta.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            detalle = error.read().decode("utf-8", "replace")[:300]
            if error.code in (401, 403):
                raise ErrorCredencial(error.code, detalle) from None
            if 400 <= error.code < 500:
                raise ErrorSolicitud(error.code, detalle) from None
            raise ServidorNoDisponible(f"HTTP {error.code}: {detalle}") from None
        except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as error:
            raise ServidorNoDisponible(str(error)) from None
        try:
            datos = json.loads(texto) if texto else {}
        except json.JSONDecodeError:
            raise ServidorNoDisponible("Respuesta que no es JSON") from None
        if not isinstance(datos, dict):
            # Todo lo acordado es un objeto JSON; otra cosa no se interpreta.
            raise ServidorNoDisponible("La respuesta no es un objeto JSON")
        return datos

    # ----------------------------------------------------------- servicios
    def salud(self) -> bool:
        if self.api == "guia":
            # Sin /health: FastAPI publica /openapi.json en todo servidor.
            return "paths" in self._solicitar("GET", "/openapi.json")
        respuesta = self._solicitar("GET", "/api/v1/health")
        return respuesta.get("status") == "ok"

    def autorizar(self, request_id: str, puerta: str, metodo: str,
                  identificador: str | None) -> DecisionCentral:
        """POST /api/v1/access-requests. El servidor decide y registra el intento."""
        if self.api == "guia":
            # POST /access/node: {door, identifier, accessMethod} -> {door, result}
            respuesta = self._solicitar("POST", "/access/node", {
                "door": puerta, "identifier": identificador, "accessMethod": metodo})
            resultado = respuesta.get("result")
            if not isinstance(resultado, str):
                raise ServidorNoDisponible("La respuesta no trae 'result'")
            return DecisionCentral(request_id, resultado, None)
        respuesta = self._solicitar("POST", "/api/v1/access-requests", {
            "requestId": request_id,
            "nodeId": self._nodo_id,
            "door": puerta,
            "accessMethod": metodo,
            "identifier": identificador,
        })
        resultado = respuesta.get("result")
        if not isinstance(resultado, str):
            raise ServidorNoDisponible("La respuesta no trae 'result'")
        user_id = respuesta.get("userId")
        if user_id is not None and not isinstance(user_id, int):
            user_id = None
        return DecisionCentral(respuesta.get("requestId", request_id), resultado, user_id)

    def sincronizar(self, eventos: list[dict]) -> dict:
        """POST /api/v1/events/sync con el formato de synchronize_events().

        Devuelve {"confirmed": [ids], "failed": [{"eventId", "code"}]}.
        """
        respuesta = self._solicitar("POST", "/api/v1/events/sync", {"events": eventos},
                                    tiempo=max(self._config.tiempo_espera_s, 10))
        confirmados = respuesta.get("confirmed")
        fallidos = respuesta.get("failed", [])
        if not isinstance(confirmados, list) or not isinstance(fallidos, list):
            raise ServidorNoDisponible("Respuesta de sincronización incompleta")
        return {"confirmed": [str(c).lower() for c in confirmados], "failed": fallidos}

    def esperar_comandos(self, espera_s: float) -> list[dict]:
        """GET largo: devuelve las órdenes pendientes para este nodo."""
        respuesta = self._solicitar(
            "GET", f"/api/v1/nodes/{self._nodo_id}/commands?wait={int(espera_s)}",
            tiempo=espera_s + 5,
        )
        comandos = respuesta.get("commands", [])
        return comandos if isinstance(comandos, list) else []

    def confirmar_comando(self, command_id: str, resultado: str) -> None:
        self._solicitar("POST", f"/api/v1/nodes/{self._nodo_id}/commands/{command_id}/ack",
                        {"outcome": resultado})

    @property
    def reporta_presencia(self) -> bool:
        return self.api == "contrato"

    def reportar_presencia(self, puerta: str, presente: bool) -> None:
        """POST /api/v1/nodes/{nodeId}/presence (Equipo 3, pedido 3.3 del Equipo 4)."""
        self._solicitar("POST", f"/api/v1/nodes/{self._nodo_id}/presence",
                        {"door": puerta, "present": bool(presente)})
