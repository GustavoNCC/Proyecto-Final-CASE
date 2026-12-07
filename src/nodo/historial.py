"""Historial local de la Raspberry para la pantalla de administración.

Junta el historial de los dos nodos lógicos (exterior e interior): cada uno lo
guarda en su SQLite (nodo/almacen.py). Las acciones del menú de administración
son de la Raspberry, no de una puerta: se guardan en el primer nodo con
puerta "-".

Es una consulta local para quien está frente al nodo. La bitácora oficial sigue
siendo la del servidor central (Equipo 3), que recibe los eventos de la bandeja.
"""
import logging
import time

from . import servicio

log = logging.getLogger(__name__)

ACCESO = "acceso"
PUERTA = "puerta"
ADMIN = "admin"


def registrar_admin(accion, actor=None, afectado=None, detalle=None):
    """Guarda una acción administrativa. Nunca interrumpe la operación.

    actor y afectado son textos para mostrar ("Nombre (1112)")."""
    nodos = servicio.todos()
    if not nodos:
        return False
    partes = [p for p in (f"sobre {afectado}" if afectado else None, detalle) if p]
    try:
        nodos[0].almacen.registrar_historial(
            ADMIN, metodo=accion, identificador=actor, resultado=None,
            detalle=" · ".join(partes) or None)
        return True
    except Exception as error:
        log.warning("[HISTORIAL] No se guardó la acción %s: %s", accion, error)
        return False


def leer(limite=500, tipo=None, dias=None, resultado=None, texto=None, puerta=None):
    """Registros de todos los nodos, del más reciente al más antiguo.

    Cada uno trae momento (epoch), tipo, metodo, identificador, resultado,
    detalle, en_linea y puerta."""
    desde = time.time() - float(dias) * 86400 if dias else None
    filas = []
    for i, nodo in enumerate(servicio.todos()):
        if puerta and nodo.puerta != puerta:
            continue
        for fila in nodo.almacen.leer_historial(limite, tipo=tipo, desde=desde):
            if fila["tipo"] == ADMIN:
                if i != 0:
                    continue
                fila["puerta"] = "-"
            else:
                fila["puerta"] = nodo.puerta
            filas.append(fila)
    if resultado:
        filas = [f for f in filas if f["resultado"] == resultado]
    if texto:
        t = texto.lower()
        filas = [f for f in filas if t in " ".join(
            str(f[c]) for c in ("identificador", "metodo", "detalle") if f[c]).lower()]
    filas.sort(key=lambda f: f["momento"], reverse=True)
    return filas[:int(limite)]
