"""Capa física del Equipo 1 dentro del nodo (una sola Raspberry, dos puertas).

El Equipo 1 es dueño de la maqueta: servos (0° cerrada, 140° abierta),
interbloqueo, cierre de la puerta cuando el PIR detecta el cruce, presencia
obligatoria para la puerta interior, alarma (ambas abiertas o estado
desconocido) y sus señales (LED verde con puerta abierta, LED rojo 2 s en
rechazo o bloqueo, buzzer solo en alarma, exito/error/fallo.wav).

El nodo NO reimplementa nada de eso. Carga los módulos del Equipo 1 sin
cambios (por omisión la copia en equipo1/ del repositorio, o la carpeta de
[raspberry_unica].equipo1) y llama a Antecamara.solicitar_apertura(), el punto
de integración que el Equipo 1 publicó en su README.

Lo único que agrega este módulo:
    cargar()              importa los módulos del Equipo 1 sin chocar con los
                          del nodo (los dos tienen hardware.py y audio.py)
    verificar_pines()     los pines del TOML deben ser los de equipo1/config.py
    SalidasCompartidas    el supervisor del Equipo 1 reescribe los LEDs cada
                          0.1 s; el LED queda encendido si lo pide el Equipo 1
                          o el nodo (p. ej. captura cancelada)
    HardwareAntecamara    el contrato de hardware que espera Antecamara, con
                          los LEDs pasando por SalidasCompartidas
    resultado_puerta()    traduce el resultado del Equipo 1 al vocabulario
                          del nodo (nodo.vocabulario)
"""
from __future__ import annotations

import importlib
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

RAIZ = Path(__file__).resolve().parents[2]
CARPETA_POR_OMISION = RAIZ / "equipo1"
MODULOS = ("config", "puertas", "interbloqueo", "audio", "hardware")


class ErrorEquipo1(Exception):
    """La capa física del Equipo 1 no se pudo cargar o no coincide con el nodo."""


@dataclass
class Equipo1:
    carpeta: Path
    config: ModuleType
    puertas: ModuleType
    interbloqueo: ModuleType
    audio: ModuleType
    hardware: ModuleType


_cargados: dict[Path, Equipo1] = {}
_candado = threading.Lock()


def silenciar_pwm_al_cerrar(gpio) -> None:
    """rpi-lgpio (RPi.GPIO en la Pi 5): si un objeto PWM se destruye después de
    GPIO.cleanup(), su __del__ intenta detener el PWM en un chip ya cerrado y
    Python imprime un TypeError ("Exception ignored in PWM.__del__"). No afecta
    a los servos (ya quedaron en 0° antes del cleanup), pero asusta en el
    registro. Aquí ese caso se ignora; el PWM se sigue deteniendo igual
    mientras el chip esté abierto."""
    clase = getattr(gpio, "PWM", None)
    original = getattr(clase, "__del__", None)
    if original is None or getattr(original, "_silenciado", False):
        return

    def __del__(self):
        try:
            original(self)
        except Exception:
            pass

    __del__._silenciado = True
    try:
        clase.__del__ = __del__
    except (TypeError, AttributeError):
        pass  # tipo de C sin __del__ modificable: no hace falta


def cargar(carpeta: str | Path | None = None) -> Equipo1:
    """Importa los módulos del Equipo 1 de `carpeta` (una vez por proceso).

    Sus módulos se llaman config, puertas, interbloqueo, audio y hardware, y se
    importan entre sí con esos nombres. Mientras se importan ocupan esos nombres
    en sys.modules; al terminar se devuelven los del nodo (src/hardware.py y
    src/audio.py) y los del Equipo 1 quedan solo en el objeto Equipo1.
    """
    carpeta = Path(carpeta or CARPETA_POR_OMISION).resolve()
    with _candado:
        if carpeta in _cargados:
            return _cargados[carpeta]
        faltan = [m for m in MODULOS if not (carpeta / f"{m}.py").is_file()]
        if faltan:
            raise ErrorEquipo1(f"En {carpeta} faltan los módulos del Equipo 1: "
                               + ", ".join(f"{m}.py" for m in faltan))
        guardados = {m: sys.modules.pop(m) for m in MODULOS if m in sys.modules}
        sys.path.insert(0, str(carpeta))
        importlib.invalidate_caches()
        try:
            modulos = {m: importlib.import_module(m) for m in MODULOS}
        except Exception as error:
            raise ErrorEquipo1(f"No se pudieron importar los módulos del Equipo 1 "
                               f"({carpeta}): {error}") from error
        finally:
            sys.path.remove(str(carpeta))
            for m in MODULOS:
                sys.modules.pop(m, None)
            sys.modules.update(guardados)
        errores = modulos["config"].errores_configuracion()
        if errores:
            raise ErrorEquipo1("Configuración del Equipo 1 no válida (config.py):\n  - "
                               + "\n  - ".join(errores))
        equipo = Equipo1(carpeta, **modulos)
        _cargados[carpeta] = equipo
        return equipo


def pines_esperados(equipo: Equipo1) -> dict[str, int]:
    """[pines] compartidos del nodo -> GPIO según equipo1/config.py."""
    c = equipo.config
    return {
        "pir": c.PIR,
        "boton_1": c.BOTONES[1],
        "boton_2": c.BOTONES[2],
        "boton_3": c.BOTONES[3],
        "boton_4": c.BOTONES[4],
        "led_verde": c.LED_VERDE,
        "led_rojo": c.LED_ROJO,
        "buzzer": c.BUZZER,
    }


def verificar_pines(sistema, equipo: Equipo1) -> list[str]:
    """Diferencias entre los TOML del nodo y la configuración del Equipo 1."""
    diferencias = []
    compartidos = sistema.nodos[0].pines
    for campo, gpio in pines_esperados(equipo).items():
        valor = getattr(compartidos, campo)
        if valor != gpio:
            diferencias.append(f"[pines].{campo} = {valor}, pero el Equipo 1 usa GPIO {gpio}")
    for nodo in sistema.nodos:
        esperado = equipo.config.SERVOS.get(nodo.nodo.puerta.lower())
        if nodo.pines.servo != esperado:
            diferencias.append(f"Servo de la puerta {nodo.nodo.puerta}: [pines].servo = "
                               f"{nodo.pines.servo}, pero el Equipo 1 usa GPIO {esperado}")
    return diferencias


# ------------------------------------------------------------------ salidas
class SalidasCompartidas:
    """LEDs que usan el Equipo 1 y el nodo a la vez.

    El supervisor del Equipo 1 fija los LEDs cada 0.1 s (verde = puerta abierta,
    rojo = rechazo o alarma). Si el nodo escribiera el GPIO directamente, el
    supervisor lo apagaría enseguida. Cada uno pide su estado y el LED queda
    encendido si cualquiera de los dos lo pide. Solo se escribe al cambiar.
    """

    LEDS = ("verde", "rojo")

    def __init__(self, hw):
        self._hw = hw
        self._pedidos: dict[tuple[str, str], bool] = {}
        self._actual: dict[str, bool | None] = {led: None for led in self.LEDS}
        self._candado = threading.Lock()

    def pedir(self, quien: str, led: str, encendido: bool) -> None:
        if led not in self.LEDS:
            raise ValueError(f"LED desconocido: {led}")
        with self._candado:
            self._pedidos[(quien, led)] = bool(encendido)
            total = any(v for (_, l), v in self._pedidos.items() if l == led)
            if total != self._actual[led]:
                self._actual[led] = total
                getattr(self._hw, f"led_{led}")(total)

    def encendido(self, led: str) -> bool:
        return bool(self._actual[led])


class HardwareAntecamara:
    """El contrato de hardware de equipo1/hardware.py que usa Antecamara, con
    los LEDs pasando por SalidasCompartidas. Todo lo demás va directo al
    hardware del Equipo 1."""

    # Seconds that a PIR detection still counts as "someone in the antechamber"
    # for the interior door's presence rule. The PIR only sees MOVEMENT: a
    # person standing still in front of the camera or the screen drops it to
    # LOW in a couple of seconds, and the authorized opening was blocked.
    MEMORIA_PRESENCIA_S = 10.0

    def __init__(self, hw, salidas: SalidasCompartidas, memoria_presencia_s=None,
                 reloj=time.monotonic):
        self._hw = hw
        self._salidas = salidas
        self.memoria_presencia_s = (self.MEMORIA_PRESENCIA_S if memoria_presencia_s is None
                                    else float(memoria_presencia_s))
        self._reloj = reloj
        self._ultima_presencia = None
        self._hilo_con_memoria = None   # thread whose next reading may use the memory

    def leer_pir(self):
        real = bool(self._hw.leer_pir())
        ahora = self._reloj()
        if real:
            self._ultima_presencia = ahora
        if self._hilo_con_memoria is not None and self._hilo_con_memoria == threading.get_ident():
            # Only the FIRST reading of the opening request (Equipo 1's presence
            # check). The next one (the PIR "at opening", used to detect the
            # crossing) is the real value, so the door still closes when the
            # person moves through.
            self._hilo_con_memoria = None
            hace = self.segundos_desde_presencia()
            if not real and hace is not None and hace <= self.memoria_presencia_s:
                print(f"[PIR] Sin movimiento ahora, pero hubo presencia hace {hace:.1f} s: "
                      "cuenta como presencia en la antecámara.", flush=True)
                return True
        return real

    def segundos_desde_presencia(self):
        """Seconds since the PIR last read HIGH (None = never)."""
        if self._ultima_presencia is None:
            return None
        return self._reloj() - self._ultima_presencia

    @contextmanager
    def presencia_reciente(self):
        """During an opening request: a detection in the last
        memoria_presencia_s seconds counts as presence (only for the request's
        presence check, and only in the thread that asks)."""
        self._hilo_con_memoria = threading.get_ident()
        try:
            yield
        finally:
            self._hilo_con_memoria = None

    def led_verde(self, encendido):
        self._salidas.pedir("equipo1", "verde", encendido)

    def led_rojo(self, encendido):
        self._salidas.pedir("equipo1", "rojo", encendido)

    def buzzer(self, encendido):
        self._hw.buzzer(encendido)

    def servo_angulo(self, puerta, angulo):
        self._hw.servo_angulo(puerta, angulo)

    def servo_soltar(self, puerta):
        self._hw.servo_soltar(puerta)


# ------------------------------------------------------------- resultados
# Resultado de Antecamara.solicitar_apertura() -> resultado físico del nodo
# (nodo.vocabulario.RESULTADO_PUERTA_A_CENTRAL). None = no hubo intento de abrir.
RESULTADO_PUERTA = {
    "ABIERTO": "abierta",
    "YA_ABIERTA": "abierta",            # ya estaba abierta esperando el cruce
    "BLOQUEADO_INTERBLOQUEO": "bloqueada_interbloqueo",
    "BLOQUEADO_SIN_PRESENCIA": "sin_presencia",
    "BLOQUEADO_ALARMA": "bloqueada_alarma",
    "FALLA": "falla_apertura",
    "RECHAZADO": None,
}


def resultado_puerta(resultado_equipo1: str) -> str | None:
    """Un resultado que el nodo no conoce se trata como falla: no se dio paso."""
    return RESULTADO_PUERTA.get(resultado_equipo1, "falla_apertura")
