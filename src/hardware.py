"""Hardware module: PIR and buttons of the node, and the Equipo 1 physical layer.

ONE Raspberry Pi drives BOTH doors. The physical part belongs to Equipo 1 and
is used without changes (equipo1/, loaded through nodo.equipo1):

    equipo1/hardware.py      HardwareReal: buttons, PIR, LEDs, buzzer and the two
                             servos (exterior GPIO 26, interior GPIO 13)
    equipo1/interbloqueo.py  Antecamara: 0 deg closed / 140 deg open, interlock,
                             closing when the PIR detects the crossing, presence
                             required for the interior door, alarm and reset
    equipo1/audio.py         Bocina: exito.wav, error.wav, fallo.wav

This module only adds what the access node needs on top of it:
    SensorPIR       the PIR enables the interaction (30 s stabilization and a
                    4 s window), as in the prototype; it never authorizes
    LectorBotones   debounced reading of buttons 1-4 (pressed = LOW)
    ControlHardware facade used by access_flow.py:
        .crear_lock() / .limpiar_lock()
        .configurar_gpio() / .inicializar_hardware()
        .puerta_activa / .elegir_puerta(puerta)   EXTERIOR or INTERIOR
        .respuesta_hardware(resultado)  asks Equipo 1 to open (or signals the
                                        rejection) and returns the physical
                                        outcome: abierta, bloqueada_interbloqueo,
                                        sin_presencia, bloqueada_alarma,
                                        falla_apertura or None
        .senal_error()                  error.wav (e.g. button 3/4 to choose door)
        .senal_captura_cancelada()      red LED 2 s + error.wav
        .estado_esta_puerta()           True closed / False open / None unknown
        .servo_reposo()                 no-op: Equipo 1 closes the door
        .cerrar_hardware()              safe to call more than once

Pins (BCM) come from equipo1/config.py; the [pines] of the TOML files must be
the same (checked by nodo.config.validar_sistema).
"""
import fcntl
import time

import RPi.GPIO as GPIO

from nodo import config as _config
from nodo import consola
from nodo import equipo1 as _equipo1

_equipo1.silenciar_pwm_al_cerrar(GPIO)

LOCK_FILE = "/tmp/control_acceso.lock"
LOCK_IDENTIFIER = "interfaz_grafica"

_SISTEMA = _config.sistema()
if not _SISTEMA.doble:
    raise RuntimeError(
        "El nodo controla las DOS puertas con una sola Raspberry: arranque con "
        "config/raspberry-unica.toml (o un archivo con [raspberry_unica]).")
EQUIPO1 = _equipo1.cargar(_SISTEMA.equipo1 or None)
_C1 = EQUIPO1.config

PIR_PIN = _C1.PIR
# GPIO -> digit, the same numbering as Equipo 1 (button number = digit).
PINES_BOTONES = {pin: str(numero) for numero, pin in sorted(_C1.BOTONES.items())}
# First button of each cycle chooses the door (Equipo 1): "1" -> EXTERIOR...
BOTON_PUERTA = {str(b): p.upper() for b, p in _C1.BOTON_PUERTA.items()}
PUERTAS = ("EXTERIOR", "INTERIOR")
PUERTA_INICIAL = _SISTEMA.puerta_inicial
# After choosing the door, time to start the identifier (Equipo 1: TIEMPO_CAPTURA).
TIEMPO_ELEGIR = _C1.TIEMPO_CAPTURA
TIEMPO_INDICADOR = _C1.TIEMPO_INDICADOR

TIEMPO_ESTABILIZACION_PIR = 30   # seconds before the PIR is trusted
# Seconds that a PIR detection is kept as "presence" after the PIR drops: it
# enables the interaction on the screen and also counts as someone in the
# antechamber for the interior door (nodo.equipo1.HardwareAntecamara).
MEMORIA_PRESENCIA_S = 10.0
VENTANA_PRESENCIA = MEMORIA_PRESENCIA_S


def _log_equipo1(mensaje):
    print(f"[EQUIPO 1] {mensaje}", flush=True)


class SensorPIR:
    """PIR presence detection with the 30 s stabilization and the 4 s window.

    actualizar() keeps .activo up to date. The sensor never authorizes access:
    it only enables the interaction. Equipo 1 reads the same PIR for its own
    rules (crossing detection and presence for the interior door).
    """

    def __init__(self):
        self.activo = False
        self._diagnostico = None
        # Retained-presence deadline; not the timer between button presses.
        self._presencia_hasta = 0.0
        self._inicio = time.monotonic()
        self._armado = False
        self._inicio_listo = False
        self._presencia_movil_hasta = 0.0

    def reiniciar(self):
        """Back to waiting: the sensor must be seen at rest again."""
        self._armado = False
        self._presencia_hasta = 0.0
        self.activo = False
        self._presencia_movil_hasta = 0.0

    def actualizar(self, ahora, ocupado, al_estar_listo):
        """ahora: time.monotonic() value. ocupado: True while a capture or a
        result is in progress. al_estar_listo: called once, when the sensor is
        stabilized and at rest for the first time."""
        presencia = GPIO.input(PIR_PIN) == GPIO.HIGH
        if presencia != self._diagnostico:
            print("[PIR]", "PRESENCIA (HIGH)" if presencia else "REPOSO (LOW)", flush=True)
            self._diagnostico = presencia
        if self._inicio_listo and self._armado and presencia:
            self._presencia_movil_hasta = ahora + VENTANA_PRESENCIA
        if ocupado:
            # A capture already started does not depend on the PIR staying active.
            return
        # Do not enable capture until 30 s have passed AND the PIR was seen LOW.
        if ahora - self._inicio < TIEMPO_ESTABILIZACION_PIR:
            self.activo = False
            return
        if not presencia and not self._armado:
            self._armado = True
            print("[LISTO] Sensor estabilizado y en reposo. Esperando presencia.", flush=True)
            if not self._inicio_listo:
                self._inicio_listo = True
                al_estar_listo()
        # While the PIR is HIGH the window is renewed. After it returns to LOW,
        # VENTANA_PRESENCIA seconds remain to start by screen or buttons.
        if presencia and self._armado:
            self._presencia_hasta = ahora + VENTANA_PRESENCIA
        activo = ahora < self._presencia_hasta
        if activo != self.activo:
            print("[PRESENCIA]", "Habilitada para pantalla y botones" if activo
                  else f"Ventana de {VENTANA_PRESENCIA:g} segundos terminada", flush=True)
        self.activo = activo

    def presencia_para_api(self, ahora):
        """Devuelve el estado móvil a partir de la última lectura del controlador."""
        if not self._inicio_listo:
            return None

        return ahora < self._presencia_movil_hasta


class LectorBotones:
    """Reads buttons 1-4 with 30 ms debounce on press and release."""

    def __init__(self):
        self._anteriores = set()
        self._crudo = None
        self._cambio = 0.0
        self._estable = None
        self._esperar_liberacion = True

    def reiniciar(self):
        """Back to waiting: a held button must be released before counting."""
        self._esperar_liberacion = True

    def leer_bajos(self):
        """Set of GPIO pins whose button is currently pressed (LOW)."""
        return {pin for pin in PINES_BOTONES if GPIO.input(pin) == GPIO.LOW}

    def detectar_pulsacion(self, bajos, ahora):
        """Returns the GPIO pin of a new accepted press, or None.

        A held button counts once. Two buttons together are ignored until
        all of them are released.
        """
        for pin in sorted(bajos - self._anteriores):
            print(f"[BOTÓN {PINES_BOTONES[pin]} / GPIO {pin}] PRESIONADO (LOW)", flush=True)
        for pin in sorted(self._anteriores - bajos):
            print(f"[BOTÓN {PINES_BOTONES[pin]} / GPIO {pin}] LIBERADO (HIGH)", flush=True)
        self._anteriores = set(bajos)
        crudo = next(iter(bajos)) if len(bajos) == 1 else ("varios" if bajos else None)
        if crudo != self._crudo:
            self._crudo = crudo
            self._cambio = ahora
            if crudo == "varios":
                self._esperar_liberacion = True
                print("[IGNORADO] Varios botones a la vez. Suelte todos antes de continuar.", flush=True)
        # A brief electrical change does not count: it must hold for 30 ms.
        if ahora - self._cambio < .030:
            return None
        self._estable = crudo
        if crudo is None:
            self._esperar_liberacion = False
            return None
        if crudo == "varios" or self._esperar_liberacion:
            return None
        self._esperar_liberacion = True
        return crudo


class ControlHardware:
    """Facade over the node inputs and the Equipo 1 anteroom."""

    def __init__(self, programar_accion):
        self._programar = programar_accion
        self.pir = SensorPIR()
        self.botones = LectorBotones()
        self._lock_handle = None
        self._gpio_iniciado = False
        self._hardware_cerrado = False
        # al_resultado_puerta(resultado) receives the physical outcome of an
        # authorized attempt (see respuesta_hardware).
        self.al_resultado_puerta = None
        self.puerta_activa = PUERTA_INICIAL
        self.antecamara = None      # equipo1/interbloqueo.py: Antecamara
        self.salidas = None         # nodo.equipo1.SalidasCompartidas
        self.bocina = None          # equipo1/audio.py: Bocina (or BocinaMuda)
        self._hw_equipo1 = None     # equipo1/hardware.py: HardwareReal

    # ---- process lock ----
    def crear_lock(self):
        # Only one instance of the program may own the GPIO.
        self._lock_handle = open(LOCK_FILE, "a+")
        try:
            fcntl.flock(self._lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock_handle.close()
            self._lock_handle = None
            raise RuntimeError("El sistema de acceso ya está activo.")
        self._lock_handle.seek(0)
        self._lock_handle.truncate()
        self._lock_handle.write(LOCK_IDENTIFIER)
        self._lock_handle.flush()

    def limpiar_lock(self):
        # The file is not deleted: only the process lock is released.
        if self._lock_handle is not None:
            self._lock_handle.seek(0)
            self._lock_handle.truncate()
            self._lock_handle.close()
            self._lock_handle = None

    # ---- initialization ----
    def configurar_gpio(self):
        self._gpio_iniciado = True
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(PIR_PIN, GPIO.IN)

    def inicializar_hardware(self):
        # Equipo 1 configures every pin of the model (buttons, PIR, LEDs,
        # buzzer and both servos) with its own HardwareReal.
        self._hw_equipo1 = EQUIPO1.hardware.HardwareReal()
        self.salidas = _equipo1.SalidasCompartidas(self._hw_equipo1)
        if getattr(GPIO, "SIMULADO", False):
            self.bocina = EQUIPO1.audio.BocinaMuda(mostrar=True)
        else:
            self.bocina = EQUIPO1.audio.Bocina()
        self._hw_antecamara = _equipo1.HardwareAntecamara(
            self._hw_equipo1, self.salidas, memoria_presencia_s=MEMORIA_PRESENCIA_S)
        self.antecamara = EQUIPO1.interbloqueo.Antecamara(
            self._hw_antecamara, self.bocina, log=_log_equipo1)
        # Both doors to 0 deg (their state is unknown until then) and the
        # Equipo 1 supervisor starts: crossing, alarm and signals.
        self.antecamara.iniciar()
        consola.registrar(self.antecamara)
        print(f"[PUERTA] Seleccionada: {self.puerta_activa}. Primer botón de cada ciclo: "
              + ", ".join(f"{b} = {p}" for b, p in BOTON_PUERTA.items()) + ".", flush=True)
        print("Estabilizando PIR para botones: 30 segundos.")

    # ---- door selection ----
    def elegir_puerta(self, puerta):
        """Door of the next attempt. Always allowed: if the other door is open,
        Equipo 1 blocks the opening (interlock) and says so."""
        puerta = puerta.upper()
        if puerta not in PUERTAS:
            raise ValueError(f"Puerta desconocida: {puerta}")
        self.puerta_activa = puerta
        return puerta

    def _puerta_equipo1(self, puerta=None):
        return self.antecamara.puertas[(puerta or self.puerta_activa).lower()]

    # ---- outputs ----
    def servo_reposo(self):
        """Kept for the callers of the prototype. The door is closed by Equipo 1
        when the PIR detects the crossing; a rejection never moves the servo."""

    def senal_error(self):
        """error.wav, as Equipo 1 does when button 3 or 4 is pressed to choose a door."""
        if self.bocina is not None:
            self.bocina.reproducir("error")

    def senal_captura_cancelada(self):
        """Incomplete capture: red LED for TIEMPO_INDICADOR s and error.wav."""
        if self.salidas is not None:
            self.salidas.pedir("nodo", "rojo", True)
            self._programar(int(TIEMPO_INDICADOR * 1000),
                            lambda: self.salidas.pedir("nodo", "rojo", False))
        self.senal_error()

    def estado_esta_puerta(self):
        """True = closed, False = open or moving, None = unknown (selected door).
        Used by the local API (GET /estado-puerta)."""
        if self.antecamara is None:
            return None
        estado = self._puerta_equipo1().estado
        if estado == EQUIPO1.puertas.CERRADA:
            return True
        if estado == EQUIPO1.puertas.DESCONOCIDO:
            return None
        return False

    def _reportar_puerta(self, resultado_puerta):
        if self.al_resultado_puerta is not None:
            try:
                self.al_resultado_puerta(resultado_puerta)
            except Exception as error:
                print("[PUERTA] No se pudo reportar el resultado:", error, flush=True)

    def respuesta_hardware(self, resultado):
        """Hands the decision to Equipo 1 (Antecamara.solicitar_apertura).

        Equipo 1 checks, in this order: alarm -> authorization -> unknown state
        -> interlock -> door already open -> presence (interior) -> open. It
        produces the signals: exito.wav + green LED + servo to 140 deg when it
        opens; error.wav + red LED 2 s on a rejection or a block; alarm signals.
        The door closes when the PIR detects the crossing.

        Returns the physical outcome for an authorized attempt (also reported to
        the central server) or None for a rejection.
        """
        autorizado = resultado == "autorizado"
        puerta = self.puerta_activa.lower()
        requiere = puerta in getattr(EQUIPO1.config, "PUERTAS_REQUIEREN_PRESENCIA", ())
        hw_antecamara = getattr(self, "_hw_antecamara", None)
        if autorizado and requiere and hasattr(hw_antecamara, "presencia_reciente"):
            # Presence in the last MEMORIA_PRESENCIA_S seconds counts for the
            # interior door, not only the PIR reading at this exact moment.
            with hw_antecamara.presencia_reciente():
                resultado_equipo1 = self.antecamara.solicitar_apertura(puerta, autorizado)
        else:
            resultado_equipo1 = self.antecamara.solicitar_apertura(puerta, autorizado)
        print(f"[EQUIPO 1] solicitar_apertura({puerta}, {autorizado}) -> {resultado_equipo1}",
              flush=True)
        if not autorizado:
            return None
        resultado_puerta = _equipo1.resultado_puerta(resultado_equipo1)
        self._reportar_puerta(resultado_puerta)
        return resultado_puerta

    # ---- shutdown ----
    def cerrar_hardware(self):
        # It can be called from the window close handler and from finally:
        # cleaning up only once avoids releasing the same resources twice.
        if self._hardware_cerrado:
            return
        self._hardware_cerrado = True
        consola.registrar(None)
        if self.antecamara is not None:
            # Same shutdown as Equipo 1's main.py: both doors back to 0 deg.
            self.antecamara.detener()
            print("[EQUIPO 1] Cerrando: regresando puertas a 0° y apagando salidas...",
                  flush=True)
            for puerta in self.antecamara.puertas.values():
                puerta.destrabar()
                puerta.cerrar()
        if self._hw_equipo1 is not None:
            self._hw_equipo1.limpiar()     # includes GPIO.cleanup()
            self._gpio_iniciado = False
        if self._gpio_iniciado:
            GPIO.cleanup()
            self._gpio_iniciado = False
