"""GPIO simulado para correr el nodo en una laptop, sin Raspberry.

Reemplaza el módulo RPi.GPIO que usan hardware.py y la capa física del
Equipo 1 (equipo1/hardware.py, que mueve los servos con GPIO.PWM). Las entradas
(PIR y botones) se controlan con el teclado; las salidas (LEDs, buzzer, servos)
se imprimen en la consola.

Teclas (escribir y presionar Enter):
    p        presencia en el PIR durante 3 segundos (cuenta como cruce)
    pir 1|0  presencia fija sí / no (como el comando del Equipo 1)
    1 2 3 4  presionar el botón 1 a 4 (se pueden escribir varios: 21111)
             el primero de cada ciclo elige puerta: 1 = exterior, 2 = interior
    ?        ayuda

Uso desde Main_code.py: --simulado (llama a instalar() antes de importar
hardware.py). En pruebas se puede usar ESTADO directamente.
"""
from __future__ import annotations

import sys
import threading
import time
import types

SIMULADO = True   # hardware.py usa la bocina muda del Equipo 1 cuando lo ve

BCM = "BCM"
IN, OUT = "IN", "OUT"
HIGH, LOW = 1, 0
PUD_UP, PUD_DOWN, PUD_OFF = "PUD_UP", "PUD_DOWN", "PUD_OFF"


class EstadoSimulado:
    def __init__(self):
        self.candado = threading.Lock()
        self.modos: dict[int, str] = {}
        self.niveles: dict[int, int] = {}
        self.nombres: dict[int, str] = {}
        self.pines_botones: dict[str, int] = {}
        self.pin_pir: int | None = None
        self.silencioso = False
        # Servo: último ancho de pulso con señal (µs) y si sigue recibiendo pulsos.
        self.servo_pos: dict[int, int] = {}
        self.servo_con_senal: dict[int, bool] = {}
        self._temporizador_pir: threading.Timer | None = None

    def nombrar(self, pin, nombre):
        self.nombres[pin] = nombre

    def nivel(self, pin) -> int:
        with self.candado:
            return self.niveles.get(pin, LOW)

    def poner(self, pin, nivel):
        with self.candado:
            self.niveles[pin] = nivel

    def pulsar(self, pin, duracion=0.12):
        """Botón con pull-up: presionado = LOW."""
        self.poner(pin, LOW)
        threading.Timer(duracion, self.poner, (pin, HIGH)).start()

    def presencia(self, segundos=3.0):
        if self.pin_pir is None:
            return
        self._cancelar_pir()
        self.poner(self.pin_pir, HIGH)
        self._temporizador_pir = threading.Timer(segundos, self.poner, (self.pin_pir, LOW))
        self._temporizador_pir.start()

    def pir_fijo(self, presente: bool):
        if self.pin_pir is None:
            return
        self._cancelar_pir()
        self.poner(self.pin_pir, HIGH if presente else LOW)

    def _cancelar_pir(self):
        if self._temporizador_pir is not None:
            self._temporizador_pir.cancel()
            self._temporizador_pir = None


ESTADO = EstadoSimulado()


def _mostrar(texto):
    if not ESTADO.silencioso:
        print(f"[SIMULADO] {texto}", flush=True)


# ------------------------------------------------------------ RPi.GPIO
def setmode(_modo):
    pass


def setwarnings(_valor):
    pass


def setup(pin, modo, pull_up_down=PUD_OFF, initial=LOW):
    with ESTADO.candado:
        ESTADO.modos[pin] = modo
        if modo == IN:
            ESTADO.niveles.setdefault(pin, HIGH if pull_up_down == PUD_UP else LOW)
        else:
            ESTADO.niveles[pin] = initial


def input(pin):  # noqa: A001 - mismo nombre que RPi.GPIO.input
    return ESTADO.nivel(pin)


def output(pin, valor):
    valor = HIGH if valor else LOW
    anterior = ESTADO.nivel(pin)
    ESTADO.poner(pin, valor)
    if anterior != valor:
        nombre = ESTADO.nombres.get(pin, f"GPIO {pin}")
        _mostrar(f"{nombre}: {'ENCENDIDO' if valor else 'apagado'}")


def cleanup(*_args):
    with ESTADO.candado:
        ESTADO.modos.clear()


class PWM:
    """RPi.GPIO.PWM a 50 Hz para los servos del Equipo 1 (o buzzer pasivo).

    ancho de pulso (µs) = ciclo de trabajo (%) × 200 a 50 Hz. Con ciclo 0 el
    servo deja de recibir pulsos y se queda donde está (servo_soltar)."""

    def __init__(self, pin, frecuencia):
        self.pin = pin
        self.frecuencia = frecuencia

    def start(self, ciclo):
        self.ChangeDutyCycle(ciclo)

    def ChangeDutyCycle(self, ciclo):  # noqa: N802 - mismo nombre que RPi.GPIO
        if ciclo <= 0:
            ESTADO.servo_con_senal[self.pin] = False
            return
        ancho = round(ciclo * 1_000_000 / self.frecuencia / 100)
        ESTADO.servo_con_senal[self.pin] = True
        if ESTADO.servo_pos.get(self.pin) != ancho:
            ESTADO.servo_pos[self.pin] = ancho
            nombre = ESTADO.nombres.get(self.pin, f"GPIO {self.pin}")
            _mostrar(f"{nombre}: {ancho} µs ({ciclo:.2f} %)")

    def stop(self):
        ESTADO.servo_con_senal[self.pin] = False


# --------------------------------------------------------- instalación
def instalar(pines=None, teclado=True, servos=None):
    """Registra el módulo falso como RPi.GPIO. Llamar antes de importar
    hardware.py. pines: config.SeccionPines (los compartidos); servos: {pin: puerta}.
    teclado=False cuando la consola de mantenimiento (nodo.consola) lee la
    terminal y entrega las teclas a procesar_teclas()."""
    este = sys.modules[__name__]
    rpi = types.ModuleType("RPi")
    rpi.GPIO = este
    sys.modules["RPi"] = rpi
    sys.modules["RPi.GPIO"] = este
    if pines is not None:
        ESTADO.pin_pir = pines.pir
        ESTADO.pines_botones = {"1": pines.boton_1, "2": pines.boton_2,
                                "3": pines.boton_3, "4": pines.boton_4}
        for nombre, pin in (("LED verde", pines.led_verde), ("LED rojo", pines.led_rojo),
                            ("Buzzer", pines.buzzer)):
            ESTADO.nombrar(pin, nombre)
        for pin in ESTADO.pines_botones.values():
            ESTADO.poner(pin, HIGH)
    for pin, puerta in (servos or {}).items():
        ESTADO.nombrar(pin, f"Servo {puerta} (GPIO {pin})")
    if teclado and sys.stdin and sys.stdin.isatty():
        threading.Thread(target=_leer_teclado, name="teclado-simulado", daemon=True).start()
    _mostrar("GPIO simulado activo. Escribe ? y Enter para ver las teclas.")


AYUDA = ("Teclas: p = presencia 3 s | pir 1|0 = presencia fija | 1 2 3 4 = botones "
         "(el primero elige puerta: 1 exterior, 2 interior; ej. 21111123123) | ? = ayuda")


def procesar_teclas(linea: str) -> None:
    texto = linea.strip().lower()
    if texto.startswith("pir"):
        valor = texto[3:].strip()
        if valor in ("1", "0", "si", "no", "on", "off"):
            ESTADO.pir_fijo(valor in ("1", "si", "on"))
            _mostrar(f"PIR fijo: {'presencia' if valor in ('1', 'si', 'on') else 'sin presencia'}")
        else:
            _mostrar("Uso: pir 1|0")
        return
    for tecla in texto:
        if tecla == "p":
            ESTADO.presencia()
            _mostrar("Presencia en el PIR (3 s)")
        elif tecla in ESTADO.pines_botones:
            ESTADO.pulsar(ESTADO.pines_botones[tecla])
            time.sleep(0.25)
        elif tecla == "?":
            _mostrar(AYUDA)


def _leer_teclado():
    for linea in sys.stdin:
        procesar_teclas(linea)
