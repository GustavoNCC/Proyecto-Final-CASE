#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Una puerta de la maqueta movida por un servo.

Un servo de 3 cables no reporta su posición, así que el estado se lleva
por software: se guarda el último ángulo que se le mandó (0° cerrada,
140° abierta). El estado es DESCONOCIDO cuando:
  - el programa arranca y todavía no se ha llevado la puerta a 0°,
  - el movimiento falla a la mitad (error al mandar el PWM),
  - se simula un atasco desde la consola ("atorar").
"""
import time

import config

CERRADA = "CERRADA"
ABIERTA = "ABIERTA"
MOVIENDO = "MOVIENDO"
DESCONOCIDO = "DESCONOCIDO"


class Puerta:
    def __init__(self, nombre, hw):
        self.nombre = nombre
        self.hw = hw
        self.estado = DESCONOCIDO
        self.angulo = None          # último ángulo confirmado; None = desconocido
        self.atorada = False        # atasco simulado

    def _mover(self, angulo, estado_final):
        if self.atorada:
            self.estado = DESCONOCIDO
            self.angulo = None
            return False
        self.estado = MOVIENDO
        try:
            self.hw.servo_angulo(self.nombre, angulo)
            time.sleep(config.TIEMPO_MOVIMIENTO)
            self.hw.servo_soltar(self.nombre)
        except Exception as e:      # el servo no respondió: no sabemos dónde quedó
            print(f"Puerta {self.nombre}: error al mover el servo: {e}")
            self.estado = DESCONOCIDO
            self.angulo = None
            return False
        self.angulo = angulo
        self.estado = estado_final
        return True

    def abrir(self):
        return self._mover(config.ANGULO_ABIERTA, ABIERTA)

    def cerrar(self):
        """Regresa a 0°: es la única forma de volver al estado CERRADA."""
        return self._mover(config.ANGULO_CERRADA, CERRADA)

    # --- Simulación de condiciones anormales (pruebas de la triada) ---
    def simular_atasco(self):
        self.atorada = True
        self.estado = DESCONOCIDO
        self.angulo = None

    def simular_forzada(self):
        """Alguien abrió la puerta a mano, sin orden del sistema."""
        self.estado = ABIERTA
        self.angulo = config.ANGULO_ABIERTA

    def destrabar(self):
        self.atorada = False

    def describir(self):
        angulo = "?" if self.angulo is None else f"{self.angulo}°"
        extra = " (atasco simulado)" if self.atorada else ""
        return f"{self.nombre:<8} {self.estado:<11} {angulo}{extra}"
