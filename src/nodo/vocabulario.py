"""Traducción entre el vocabulario interno del nodo y el del servidor central.

El prototipo usa resultados y mecanismos en español (los cuatro resultados de
access_logic.py). El Equipo 3 definió los suyos en inglés en
CentralServerInformationManagement (src/authorization.py y demo/):

    resultados: "authorized", "no permission", "not recognized", "system error"
    métodos:    "buttons", "GUI", "facial", "mobile"
    puertas:    "EXTERIOR", "INTERIOR"

Las pantallas, el audio y el hardware siguen usando el vocabulario interno.
Solo lo que viaja al servidor se traduce aquí.
"""

RESULTADO_A_CENTRAL = {
    "autorizado": "authorized",
    "sin_permiso": "no permission",
    "no_reconocido": "not recognized",
    "error_sistema": "system error",
}
RESULTADO_DESDE_CENTRAL = {v: k for k, v in RESULTADO_A_CENTRAL.items()}

METODO_A_CENTRAL = {
    "botones": "buttons",
    "interfaz_grafica": "GUI",
    "facial": "facial",
    "app_movil": "mobile",
}

# Lo que pasó físicamente con la puerta después de una autorización
# (BPMN del Equipo 3: "Attempt opening and capture the actual outcome").
# Caben en el VARCHAR(32) de access_attempts.result. Vienen de los resultados
# de Antecamara.solicitar_apertura() del Equipo 1 (nodo.equipo1.RESULTADO_PUERTA).
RESULTADO_PUERTA_A_CENTRAL = {
    "abierta": "door opened",                       # ABIERTO / YA_ABIERTA
    "bloqueada_interbloqueo": "interlock blocked",  # BLOQUEADO_INTERBLOQUEO
    "falla_apertura": "opening failed",             # FALLA
    "sin_presencia": "no presence",                 # BLOQUEADO_SIN_PRESENCIA
    # BLOQUEADO_ALARMA: valor agregado por el Equipo 3 a su lista cerrada el
    # 6 dic (server/contract.py, a pedido del Equipo 2). Antes iba como
    # "interlock blocked".
    "bloqueada_alarma": "alarm active",
}


def resultado_central(resultado_interno: str) -> str:
    return RESULTADO_A_CENTRAL.get(resultado_interno, "system error")


def resultado_interno(resultado_central: str) -> str:
    """Un valor desconocido del servidor se trata como error: nunca abre."""
    return RESULTADO_DESDE_CENTRAL.get(resultado_central, "error_sistema")


def metodo_central(metodo_interno: str) -> str:
    try:
        return METODO_A_CENTRAL[metodo_interno]
    except KeyError:
        raise ValueError(f"Método de acceso desconocido: {metodo_interno}") from None
