#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interbloqueo de la antecámara: coordina la puerta exterior y la interior.

Reglas:
  1. Antes de abrir una puerta se comprueba el estado de la otra. Si la
     otra no está CERRADA, la apertura se bloquea.
  2. Una puerta abierta se cierra cuando el PIR de la antecámara detecta
     el cruce de la persona (un cambio en el PIR desde que se abrió) y
     pasan TIEMPO_PASO segundos. Si nadie cruza, la puerta se queda
     abierta y la otra no se puede abrir.
  3. Condición anormal -> ALARMA: ambas puertas abiertas, o el estado de
     una puerta es DESCONOCIDO. En alarma no se abre nada (LED rojo y
     buzzer intermitentes, fallo.wav) hasta que se escriba "reset".
  4. La puerta interior (config.PUERTAS_REQUIEREN_PRESENCIA) solo abre si
     el PIR detecta a alguien en la antecámara. Sin presencia se bloquea
     cualquier apertura: botones, consola o solicitar_apertura().

Aquí no se identifica a nadie: la autorización llega ya resuelta
(clave simulada o comando de consola).
"""
import threading
import time

import config
from puertas import Puerta, CERRADA, ABIERTA, DESCONOCIDO

# Resultados de una solicitud de apertura
ABIERTO = "ABIERTO"
RECHAZADO = "RECHAZADO"
BLOQUEADO = "BLOQUEADO_INTERBLOQUEO"
EN_ALARMA = "BLOQUEADO_ALARMA"
YA_ABIERTA = "YA_ABIERTA"
FALLA = "FALLA"
SIN_PRESENCIA = "BLOQUEADO_SIN_PRESENCIA"

NOMBRES = ("exterior", "interior")


def _hora():
    return time.strftime("%H:%M:%S")


def registrar(mensaje):
    print(f"[{_hora()}] {mensaje}", flush=True)


class Antecamara:
    def __init__(self, hw, bocina, log=registrar, reloj=time.monotonic):
        self.hw = hw
        self.bocina = bocina
        self.log = log
        self.reloj = reloj
        self.puertas = {n: Puerta(n, hw) for n in NOMBRES}
        self.alarma = None              # motivo de la alarma, None = normal
        self._candado = threading.RLock()
        self._pir_al_abrir = {}         # lectura del PIR cuando se abrió cada puerta
        self._cruce = {}                # momento en que el PIR cambió (cruce)
        self._pir_anterior = None
        self._rojo_hasta = 0
        self._parpadeo = False
        self._siguiente_parpadeo = 0
        self._siguiente_audio_alarma = 0
        self._detener = threading.Event()
        self._hilo = None

    # ------------------------------------------------------------------
    # Arranque y paro
    # ------------------------------------------------------------------
    def iniciar(self, supervisor=True):
        """Lleva ambas puertas a 0°: al arrancar su estado es DESCONOCIDO."""
        with self._candado:
            self.log("Inicializando: llevando ambas puertas a 0° (cerradas)...")
            for puerta in self.puertas.values():
                puerta.cerrar()
            if all(p.estado == CERRADA for p in self.puertas.values()):
                self.log("Puertas cerradas. Sistema listo.")
            else:
                self._activar_alarma("no se pudo confirmar el estado inicial de las puertas")
        if supervisor:
            self._hilo = threading.Thread(target=self._supervisar, daemon=True)
            self._hilo.start()

    def detener(self):
        self._detener.set()
        if self._hilo:
            self._hilo.join(timeout=2)

    def _supervisar(self):
        while not self._detener.is_set():
            try:
                self.revisar()
            except Exception as e:      # el supervisor nunca debe morir
                self.log(f"Error en el supervisor: {e}")
            time.sleep(config.INTERVALO_SUPERVISOR)

    # ------------------------------------------------------------------
    # Solicitudes de apertura
    # ------------------------------------------------------------------
    def otra(self, nombre):
        return self.puertas["interior" if nombre == "exterior" else "exterior"]

    def clave_valida(self, nombre, clave):
        """Autorización simulada: sustituye la respuesta del equipo de identificación."""
        return clave in config.CLAVES_VALIDAS.get(nombre, set())

    def solicitar_con_clave(self, nombre, clave):
        autorizado = self.clave_valida(nombre, clave)
        self.log(f"Clave para puerta {nombre}: {'VÁLIDA' if autorizado else 'NO VÁLIDA'}")
        return self.solicitar_apertura(nombre, autorizado)

    def solicitar_apertura(self, nombre, autorizado):
        with self._candado:
            puerta = self.puertas[nombre]
            otra = self.otra(nombre)

            if self.alarma:
                self.log(f"Solicitud para puerta {nombre} ignorada: sistema en ALARMA "
                         f"({self.alarma}). Escriba 'reset'.")
                return EN_ALARMA

            if not autorizado:
                self.log(f"ACCESO RECHAZADO a la puerta {nombre}.")
                self._indicar_rechazo()
                return RECHAZADO

            # Comprobación del estado de la otra puerta, justo antes de mover.
            if otra.estado == DESCONOCIDO or puerta.estado == DESCONOCIDO:
                self._activar_alarma("estado de una puerta desconocido al solicitar apertura")
                return EN_ALARMA
            if otra.estado != CERRADA:
                self.log(f"BLOQUEADO: no se puede abrir la puerta {nombre} porque la "
                         f"puerta {otra.nombre} está {otra.estado}.")
                self._indicar_rechazo()
                return BLOQUEADO
            if puerta.estado == ABIERTA:
                self.log(f"La puerta {nombre} ya está abierta.")
                return YA_ABIERTA

            # Regla de presencia: sin nadie en la antecámara esta puerta no abre.
            if nombre in config.PUERTAS_REQUIEREN_PRESENCIA and not self.hw.leer_pir():
                self.log(f"BLOQUEADO: la puerta {nombre} solo abre si el PIR detecta "
                         "a alguien en la antecámara.")
                self._indicar_rechazo()
                return SIN_PRESENCIA

            self.log(f"ACCESO AUTORIZADO: abriendo puerta {nombre} a {config.ANGULO_ABIERTA}°...")
            self.bocina.reproducir("exito")
            self.hw.led_verde(True)
            if not puerta.abrir():
                self._activar_alarma(f"la puerta {nombre} no completó la apertura")
                return FALLA

            self._pir_al_abrir[nombre] = self.hw.leer_pir()
            self._cruce[nombre] = None
            quien = "con alguien" if self._pir_al_abrir[nombre] else "sin nadie"
            self.log(f"Puerta {nombre} ABIERTA. Antecámara {quien}; se cerrará al "
                     f"detectar el cruce en el PIR. La puerta {otra.nombre} queda bloqueada.")
            return ABIERTO

    def cerrar(self, nombre, motivo="orden manual"):
        with self._candado:
            puerta = self.puertas[nombre]
            self.log(f"Cerrando puerta {nombre} ({motivo})...")
            if puerta.cerrar():
                self.log(f"Puerta {nombre} CERRADA (0°).")
                self._pir_al_abrir.pop(nombre, None)
                self._cruce.pop(nombre, None)
                return True
            self._activar_alarma(f"la puerta {nombre} no pudo regresar a 0°")
            return False

    # ------------------------------------------------------------------
    # Supervisión periódica: alarmas, cierre por PIR y señales
    # ------------------------------------------------------------------
    def revisar(self):
        with self._candado:
            ahora = self.reloj()
            pir = self.hw.leer_pir()
            if pir != self._pir_anterior:
                if self._pir_anterior is not None:
                    self.log(f"PIR: {'presencia detectada' if pir else 'sin presencia'} "
                             "en la antecámara.")
                self._pir_anterior = pir

            self._comprobar_condiciones()

            if not self.alarma:
                self._cerrar_tras_cruce(ahora, pir)

            self._actualizar_senales(ahora)

    def _comprobar_condiciones(self):
        if self.alarma:
            return
        estados = {n: p.estado for n, p in self.puertas.items()}
        desconocidas = [n for n, e in estados.items() if e == DESCONOCIDO]
        if desconocidas:
            self._activar_alarma(f"estado desconocido de la puerta {', '.join(desconocidas)}")
        elif all(e != CERRADA for e in estados.values()):
            self._activar_alarma("ambas puertas abiertas")

    def _cerrar_tras_cruce(self, ahora, pir):
        for nombre, puerta in self.puertas.items():
            if puerta.estado != ABIERTA or nombre not in self._pir_al_abrir:
                continue
            if self._cruce.get(nombre) is None:
                if pir != self._pir_al_abrir[nombre]:
                    self._cruce[nombre] = ahora
                    self.log(f"Cruce detectado por la puerta {nombre}; se cierra en "
                             f"{config.TIEMPO_PASO} s.")
            elif ahora - self._cruce[nombre] >= config.TIEMPO_PASO:
                self.cerrar(nombre, "cruce detectado por el PIR")

    def _actualizar_senales(self, ahora):
        if self.alarma:
            if ahora >= self._siguiente_parpadeo:
                self._parpadeo = not self._parpadeo
                self.hw.led_rojo(self._parpadeo)
                self.hw.buzzer(self._parpadeo)
                self._siguiente_parpadeo = ahora + config.ALARMA_PARPADEO
            if ahora >= self._siguiente_audio_alarma:
                self.bocina.reproducir("fallo")
                self._siguiente_audio_alarma = ahora + config.ALARMA_REPETIR_AUDIO
            self.hw.led_verde(False)
            return
        self.hw.buzzer(False)
        self.hw.led_rojo(ahora < self._rojo_hasta)
        self.hw.led_verde(any(p.estado == ABIERTA for p in self.puertas.values()))

    # ------------------------------------------------------------------
    # Alarma
    # ------------------------------------------------------------------
    def _activar_alarma(self, motivo):
        if self.alarma:
            return
        self.alarma = motivo
        self._siguiente_parpadeo = 0
        self._siguiente_audio_alarma = 0
        self.log("!" * 60)
        self.log(f"ALARMA: {motivo}. Operación normal detenida.")
        self.log("Revise la maqueta y escriba 'reset' para volver a 0° ambas puertas.")
        self.log("!" * 60)
        self._actualizar_senales(self.reloj())

    def reset(self):
        """Quita atascos simulados, regresa ambas puertas a 0° y sale de la alarma."""
        with self._candado:
            self.log("RESET: regresando ambas puertas a 0°...")
            for puerta in self.puertas.values():
                puerta.destrabar()
                puerta.cerrar()
            self._pir_al_abrir.clear()
            self._cruce.clear()
            if all(p.estado == CERRADA for p in self.puertas.values()):
                self.alarma = None
                self._parpadeo = False
                self._rojo_hasta = 0
                self.hw.led_rojo(False)
                self.hw.buzzer(False)
                self.hw.led_verde(False)
                self.log("Ambas puertas CERRADAS. Sistema en operación normal.")
                return True
            self.alarma = None   # se vuelve a activar con el motivo actual
            self._activar_alarma("el reset no pudo cerrar ambas puertas")
            return False

    # ------------------------------------------------------------------
    # Señales y simulación
    # ------------------------------------------------------------------
    def _indicar_rechazo(self):
        self.bocina.reproducir("error")
        self._rojo_hasta = self.reloj() + config.TIEMPO_INDICADOR
        self.hw.led_rojo(True)

    def simular_atasco(self, nombre):
        with self._candado:
            self.puertas[nombre].simular_atasco()
            self.log(f"(simulación) Servo de la puerta {nombre} atorado: estado DESCONOCIDO.")
        self.revisar()

    def simular_forzada(self, nombre):
        with self._candado:
            self.puertas[nombre].simular_forzada()
            self.log(f"(simulación) Puerta {nombre} abierta a mano, sin orden del sistema.")
        self.revisar()

    def estado(self):
        with self._candado:
            lineas = ["Estado de la antecámara:"]
            for puerta in self.puertas.values():
                lineas.append("  " + puerta.describir())
            lineas.append(f"  PIR      {'presencia' if self.hw.leer_pir() else 'sin presencia'}")
            lineas.append(f"  Sistema  {'ALARMA: ' + self.alarma if self.alarma else 'normal'}")
            return "\n".join(lineas)
