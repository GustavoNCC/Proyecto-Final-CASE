"""Consola de mantenimiento en la terminal donde corre el nodo.

Son los comandos de mantenimiento del programa del Equipo 1 (main.py) sobre la
misma Antecamara, para salir de la ALARMA y para repetir su plan de pruebas
(C1-C6) con el nodo completo:

    estado               puertas, PIR y alarma
    reset                sale de la alarma y regresa ambas puertas a 0°
    cerrar <puerta>      cierre manual (mantenimiento)
    atorar <puerta>      simula servo atorado -> DESCONOCIDO -> alarma
    forzar <puerta>      simula puerta abierta a mano (con la otra abierta -> alarma)
    ayuda

No incluye «autorizar»/«rechazar» del Equipo 1: en el nodo toda apertura pasa
por la validación y el servidor central (y queda en la bitácora).

Con --simulado, lo que no es un comando se entrega al GPIO simulado (teclas p,
1-4, pir 1|0). Sin terminal (servicio systemd) no hay consola: reiniciar el
servicio lleva ambas puertas a 0° igual que «reset».
"""
from __future__ import annotations

import sys
import threading

ALIAS = {
    "exterior": "exterior", "ext": "exterior", "e": "exterior",
    "interior": "interior", "int": "interior", "i": "interior",
}
AYUDA = """Consola de mantenimiento (Equipo 1):
  estado | reset | cerrar <puerta> | atorar <puerta> | forzar <puerta> | ayuda
  <puerta> = exterior | interior (o ext | int)"""
COMANDOS = {"estado", "reset", "cerrar", "atorar", "forzar", "ayuda", "help"}

_antecamara = None


def registrar(antecamara) -> None:
    """hardware.py registra la Antecamara al iniciar y None al cerrar."""
    global _antecamara
    _antecamara = antecamara


def es_comando(linea: str) -> bool:
    partes = linea.strip().lower().split()
    return bool(partes) and partes[0] in COMANDOS


def ejecutar(linea: str, antecamara=None) -> str:
    """Ejecuta un comando y devuelve el texto a mostrar."""
    antecamara = antecamara or _antecamara
    partes = linea.strip().lower().split()
    if not partes:
        return ""
    comando, args = partes[0], partes[1:]
    if comando in ("ayuda", "help"):
        return AYUDA
    if antecamara is None:
        return "La antecámara aún no está lista (el hardware se está iniciando)."
    if comando == "estado":
        return antecamara.estado()
    if comando == "reset":
        return ("Sistema en operación normal." if antecamara.reset()
                else "Sigue en ALARMA: alguna puerta no confirmó 0°.")
    if comando in ("cerrar", "atorar", "forzar"):
        if not args or args[0] not in ALIAS:
            return f"Uso: {comando} exterior|interior"
        puerta = ALIAS[args[0]]
        if comando == "cerrar":
            antecamara.cerrar(puerta)
        elif comando == "atorar":
            antecamara.simular_atasco(puerta)
        else:
            antecamara.simular_forzada(puerta)
        return antecamara.estado()
    return f"Comando desconocido: {comando}. Escriba 'ayuda'."


def iniciar(otras_teclas=None) -> threading.Thread | None:
    """Lee la terminal en un hilo. otras_teclas(linea): GPIO simulado."""
    if not (sys.stdin and sys.stdin.isatty()):
        return None

    def leer():
        for linea in sys.stdin:
            if es_comando(linea):
                texto = ejecutar(linea)
                if texto:
                    print(texto, flush=True)
            elif otras_teclas is not None:
                otras_teclas(linea)
            elif linea.strip():
                print(AYUDA, flush=True)

    hilo = threading.Thread(target=leer, name="consola-mantenimiento", daemon=True)
    hilo.start()
    print("[CONSOLA] Escriba 'ayuda' para los comandos de mantenimiento (reset, estado...).",
          flush=True)
    return hilo
