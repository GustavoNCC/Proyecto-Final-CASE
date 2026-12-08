#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Acceso al hardware. Hay dos versiones con los mismos métodos:

- HardwareReal: GPIO de la Raspberry Pi (RPi.GPIO; en la Pi 5 lo da
  el paquete rpi-lgpio).
- HardwareSimulado: guarda todo en memoria para probar en una PC sin
  Raspberry. El PIR y los botones se manejan desde la consola.

Aquí no hay lógica de puertas ni de interbloqueo.
"""
import threading
import time

from config import (
    BOTONES, PIR, LED_VERDE, LED_ROJO, BUZZER, BUZZER_ACTIVO,
    BUZZER_FRECUENCIA, SERVOS, SERVO_DUTY_0, SERVO_DUTY_180, TIEMPO_DEBOUNCE,
)


def duty_de_angulo(angulo):
    """Ciclo de trabajo (%) a 50 Hz para un ángulo de 0 a 180."""
    return SERVO_DUTY_0 + (SERVO_DUTY_180 - SERVO_DUTY_0) * angulo / 180.0


class HardwareReal:
    def __init__(self):
        import RPi.GPIO as GPIO
        self.GPIO = GPIO
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)

        for pin in BOTONES.values():
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

        GPIO.setup(PIR, GPIO.IN)

        for pin in (LED_VERDE, LED_ROJO, BUZZER):
            GPIO.setup(pin, GPIO.OUT)
            GPIO.output(pin, GPIO.LOW)

        self._pwm_buzzer = None
        if not BUZZER_ACTIVO:
            self._pwm_buzzer = GPIO.PWM(BUZZER, BUZZER_FRECUENCIA)

        self._pwm = {}
        for puerta, pin in SERVOS.items():
            GPIO.setup(pin, GPIO.OUT)
            pwm = GPIO.PWM(pin, 50)
            pwm.start(0)
            self._pwm[puerta] = pwm

        self._detener = threading.Event()
        self._hilo_botones = None

    # --- Entradas ---
    def leer_pir(self):
        return self.GPIO.input(PIR) == self.GPIO.HIGH

    def iniciar_botones(self, al_presionar):
        """Llama al_presionar(numero) una vez por cada pulsación."""
        def vigilar():
            GPIO = self.GPIO
            presionado = {n: False for n in BOTONES}
            while not self._detener.is_set():
                for numero, pin in BOTONES.items():
                    abajo = GPIO.input(pin) == GPIO.LOW
                    if abajo and not presionado[numero]:
                        time.sleep(0.02)                  # confirmar que no es ruido
                        if GPIO.input(pin) == GPIO.LOW:
                            presionado[numero] = True
                            al_presionar(numero)
                            time.sleep(TIEMPO_DEBOUNCE)
                    elif not abajo and presionado[numero]:
                        presionado[numero] = False
                time.sleep(0.01)

        self._hilo_botones = threading.Thread(target=vigilar, daemon=True)
        self._hilo_botones.start()

    # --- Salidas ---
    def led_verde(self, encendido):
        self.GPIO.output(LED_VERDE, self.GPIO.HIGH if encendido else self.GPIO.LOW)

    def led_rojo(self, encendido):
        self.GPIO.output(LED_ROJO, self.GPIO.HIGH if encendido else self.GPIO.LOW)

    def buzzer(self, encendido):
        if self._pwm_buzzer is not None:
            if encendido:
                self._pwm_buzzer.start(50)
            else:
                self._pwm_buzzer.stop()
        else:
            self.GPIO.output(BUZZER, self.GPIO.HIGH if encendido else self.GPIO.LOW)

    def servo_angulo(self, puerta, angulo):
        self._pwm[puerta].ChangeDutyCycle(duty_de_angulo(angulo))

    def servo_soltar(self, puerta):
        """Deja de mandar pulsos: el servo se queda donde está y no vibra."""
        self._pwm[puerta].ChangeDutyCycle(0)

    def limpiar(self):
        self._detener.set()
        for pwm in self._pwm.values():
            pwm.stop()
        self.buzzer(False)
        self.led_verde(False)
        self.led_rojo(False)
        self.GPIO.cleanup()


class HardwareSimulado:
    """Mismo contrato que HardwareReal, sin GPIO."""

    def __init__(self, mostrar=False):
        self.pir = False
        self.verde = False
        self.rojo = False
        self.sonando = False
        self.duty = {p: 0 for p in SERVOS}
        self.angulos = {p: None for p in SERVOS}
        self.servo_falla = set()   # puertas cuyo servo "no responde"
        self.mostrar = mostrar

    def leer_pir(self):
        return self.pir

    def iniciar_botones(self, al_presionar):
        pass   # en simulación los botones se presionan con el comando "boton N"

    def led_verde(self, encendido):
        if self.mostrar and encendido != self.verde:
            print(f"   (sim) LED verde {'ON' if encendido else 'OFF'}")
        self.verde = encendido

    def led_rojo(self, encendido):
        self.rojo = encendido

    def buzzer(self, encendido):
        self.sonando = encendido

    def servo_angulo(self, puerta, angulo):
        if puerta in self.servo_falla:
            raise RuntimeError(f"servo {puerta} sin respuesta")
        self.duty[puerta] = duty_de_angulo(angulo)
        self.angulos[puerta] = angulo
        if self.mostrar:
            print(f"   (sim) servo {puerta} -> {angulo}° (duty {self.duty[puerta]:.2f} %)")

    def servo_soltar(self, puerta):
        self.duty[puerta] = 0

    def limpiar(self):
        pass
