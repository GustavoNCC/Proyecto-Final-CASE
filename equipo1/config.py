#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Configuración de la maqueta de la antecámara (Equipo 1).
Todo lo que se calibra en la maqueta se cambia aquí, sin tocar la lógica.
Los pines usan numeración BCM (GPIO), no el número físico del conector.
"""
import os

# --- Botones (otra pata a GND, pull-up interno: presionado = LOW) ---
# El número de botón es el dígito que se teclea.
BOTONES = {
    1: 14,   # pin físico 8
    2: 15,   # pin físico 10
    3: 18,   # pin físico 12
    4: 22,   # pin físico 15
}

# Al inicio de cada ciclo, el primer botón elige la puerta.
BOTON_PUERTA = {
    1: "exterior",
    2: "interior",
}

# --- Sensores y señales ---
PIR = 27          # pin físico 13 (presencia dentro de la antecámara)
LED_VERDE = 23    # pin físico 16
LED_ROJO = 24     # pin físico 18
BUZZER = 25       # pin físico 22

# True = buzzer activo (suena con HIGH). False = buzzer pasivo (necesita PWM).
BUZZER_ACTIVO = True
BUZZER_FRECUENCIA = 2000   # Hz, solo para buzzer pasivo

# --- Servos de las puertas (señal; alimentación con 5 V externos) ---
SERVOS = {
    "exterior": 26,   # pin físico 37 (servo 1)
    "interior": 13,   # pin físico 33 (servo 2)
}

ANGULO_CERRADA = 0
ANGULO_ABIERTA = 140

# Ciclo de trabajo (%) a 50 Hz para 0° y 180°. Valores típicos de un
# SG90; si la puerta no llega a 0° o a 140° exactos, calibrar aquí.
SERVO_DUTY_0 = 2.5
SERVO_DUTY_180 = 12.5

# Segundos que se le dan al servo para llegar a la posición. Después se
# dejan de mandar pulsos para que no vibre.
TIEMPO_MOVIMIENTO = 0.8

# --- Clave (autorización simulada) ---
# Este equipo no identifica usuarios: las claves válidas son una
# simulación de la respuesta del equipo de identificación.
LONGITUD_CLAVE = 4
CLAVES_VALIDAS = {
    "exterior": {"1234", "4321"},
    "interior": {"1234", "4321"},
}

# Puertas que solo abren si el PIR detecta a alguien dentro de la antecámara.
# La interior: al laboratorio solo se pasa desde una antecámara ocupada.
# Sin excepción: con la antecámara vacía la interior no abre por ningún medio.
PUERTAS_REQUIEREN_PRESENCIA = {"interior"}

# --- Tiempos (segundos) ---
TIEMPO_DEBOUNCE = 0.2      # rebote de los botones
TIEMPO_CAPTURA = 15        # sin presionar nada -> se cancela la clave a medias
TIEMPO_PASO = 2            # tras detectar el cruce en el PIR, espera antes de cerrar
TIEMPO_INDICADOR = 2       # LED rojo encendido en un rechazo o bloqueo
INTERVALO_SUPERVISOR = 0.1 # cada cuánto se revisan puertas, PIR y alarma
ALARMA_PARPADEO = 0.5      # LED rojo y buzzer intermitentes en alarma
ALARMA_REPETIR_AUDIO = 8   # cada cuánto se repite fallo.wav en alarma

# --- Audio (bocina USB) ---
_CARPETA = os.path.dirname(os.path.abspath(__file__))
AUDIO_EXITO = os.path.join(_CARPETA, "sounds", "exito.wav")
AUDIO_ERROR = os.path.join(_CARPETA, "sounds", "error.wav")
AUDIO_FALLO = os.path.join(_CARPETA, "sounds", "fallo.wav")

# Nombre (o parte) de la bocina como aparece en `aplay -l`. Se busca por
# nombre porque el número de tarjeta cambia al reiniciar.
AUDIO_TARJETA = "Jabra"

# Dispositivo ALSA fijo, ej. "plughw:CARD=Link370,DEV=0".
# None = buscar por AUDIO_TARJETA; si falla se intenta con "default".
AUDIO_DEVICE = None


# --- Validación (se ejecuta al arrancar main.py) ---
def errores_configuracion():
    """Revisa la configuración de este módulo y regresa una lista de errores
    (vacía si todo está bien). No toca el hardware."""
    errores = []

    # 1. Ningún GPIO puede tener dos funciones.
    pines = {}
    for nombre, pin in (
        [(f"BOTONES[{b}]", p) for b, p in BOTONES.items()]
        + [("PIR", PIR), ("LED_VERDE", LED_VERDE), ("LED_ROJO", LED_ROJO), ("BUZZER", BUZZER)]
        + [(f"SERVOS[{s!r}]", p) for s, p in SERVOS.items()]
    ):
        if not isinstance(pin, int) or not 0 <= pin <= 27:
            errores.append(f"{nombre} = {pin!r}: debe ser un GPIO BCM entre 0 y 27")
        elif pin in pines:
            errores.append(f"{nombre} y {pines[pin]} usan el mismo GPIO {pin}")
        else:
            pines[pin] = nombre

    # 2. Puertas consistentes entre servos, botones de puerta y claves.
    puertas = set(SERVOS)
    for boton, puerta in BOTON_PUERTA.items():
        if boton not in BOTONES:
            errores.append(f"BOTON_PUERTA usa el botón {boton}, que no está en BOTONES")
        if puerta not in puertas:
            errores.append(f"BOTON_PUERTA[{boton}] = {puerta!r} no está en SERVOS")
    if set(CLAVES_VALIDAS) != puertas:
        errores.append(f"CLAVES_VALIDAS debe tener exactamente las puertas {sorted(puertas)}")

    # 3. Cada clave debe poder teclearse con los botones que existen.
    digitos = {str(b) for b in BOTONES}
    for puerta, claves in CLAVES_VALIDAS.items():
        for clave in claves:
            if len(clave) != LONGITUD_CLAVE:
                errores.append(f"Clave {clave!r} de la puerta {puerta}: "
                               f"debe tener {LONGITUD_CLAVE} dígitos")
            elif not set(clave) <= digitos:
                errores.append(f"Clave {clave!r} de la puerta {puerta}: solo puede usar "
                               f"los dígitos {''.join(sorted(digitos))} (botones existentes)")

    # 4. Ángulos del servo.
    for nombre, angulo in (("ANGULO_CERRADA", ANGULO_CERRADA), ("ANGULO_ABIERTA", ANGULO_ABIERTA)):
        if not 0 <= angulo <= 180:
            errores.append(f"{nombre} = {angulo}: debe estar entre 0 y 180")
    if ANGULO_CERRADA == ANGULO_ABIERTA:
        errores.append("ANGULO_CERRADA y ANGULO_ABIERTA no pueden ser iguales")

    return errores


def validar():
    """Lanza ValueError con todos los errores si la configuración no es válida."""
    errores = errores_configuracion()
    if errores:
        raise ValueError("Configuración no válida (config.py):\n  - " + "\n  - ".join(errores))
