#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sonidos por la bocina USB con aplay (misma lógica que src/exit.py del
proyecto): busca la tarjeta por nombre y, si falla, usa "default".

Los sonidos se reproducen en un hilo aparte: una puerta o una alarma
nunca esperan a que termine el audio, y si el audio falla solo se avisa.

Prueba en la Raspberry:  python3 audio.py exito|error|fallo
"""
import os
import re
import subprocess
import sys
import threading

from config import AUDIO_EXITO, AUDIO_ERROR, AUDIO_FALLO, AUDIO_DEVICE, AUDIO_TARJETA

_TARJETAS = "/proc/asound/cards"
_LINEA_TARJETA = re.compile(r"^\s*\d+\s+\[(\S+)\s*\]:")

SONIDOS = {
    "exito": AUDIO_EXITO,   # acceso autorizado, se abre la puerta
    "error": AUDIO_ERROR,   # clave rechazada o bloqueo por interbloqueo
    "fallo": AUDIO_FALLO,   # alarma
}


def _buscar_tarjeta(nombre):
    try:
        with open(_TARJETAS, encoding="utf-8", errors="replace") as f:
            lineas = f.read().splitlines()
    except OSError:
        return None
    actual = None
    for linea in lineas:
        coincidencia = _LINEA_TARJETA.match(linea)
        if coincidencia:
            actual = coincidencia.group(1)
        if actual and nombre.lower() in linea.lower():
            return actual
    return None


def dispositivos_audio():
    candidatos = []
    if AUDIO_DEVICE:
        candidatos.append(AUDIO_DEVICE)
    else:
        tarjeta = _buscar_tarjeta(AUDIO_TARJETA)
        if tarjeta:
            candidatos.append(f"plughw:CARD={tarjeta},DEV=0")
    if "default" not in candidatos:
        candidatos.append("default")
    return candidatos


def _reproducir(archivo):
    if not os.path.exists(archivo):
        print("Audio no encontrado:", archivo)
        return False
    for dispositivo in dispositivos_audio():
        try:
            subprocess.run(["aplay", "-q", "-D", dispositivo, archivo],
                           check=True, timeout=10, capture_output=True, text=True)
            return True
        except subprocess.CalledProcessError as e:
            detalle = (e.stderr or "").strip() or f"código {e.returncode}"
            print(f"Audio: falló en {dispositivo}: {detalle}")
        except subprocess.TimeoutExpired:
            print(f"Audio: aplay no terminó a tiempo en {dispositivo}")
        except OSError as e:
            print("Audio: aplay no disponible:", e)
            return False
    return False


class Bocina:
    """Reproduce un sonido a la vez, sin bloquear al que lo pide."""

    def __init__(self):
        self._candado = threading.Lock()

    def reproducir(self, nombre):
        archivo = SONIDOS[nombre]

        def tocar():
            # Si ya hay un sonido sonando, este se descarta: no se encolan.
            if self._candado.acquire(blocking=False):
                try:
                    _reproducir(archivo)
                finally:
                    self._candado.release()

        threading.Thread(target=tocar, daemon=True).start()


class BocinaMuda:
    """Para la simulación y las pruebas: solo registra lo que sonaría."""

    def __init__(self, mostrar=False):
        self.historial = []
        self.mostrar = mostrar

    def reproducir(self, nombre):
        self.historial.append(nombre)
        if self.mostrar:
            print(f"   (sim) bocina: {nombre}.wav")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in SONIDOS:
        print("Dispositivos a probar:", ", ".join(dispositivos_audio()))
        ok = _reproducir(SONIDOS[sys.argv[1]])
        print("Reproducido correctamente." if ok else "No se pudo reproducir.")
        sys.exit(0 if ok else 1)
    print("Uso: python3 audio.py exito|error|fallo")
    sys.exit(2)
