"""Headless mode module: physical operation without a window (SSH).

ModoBotones reuses the whole capture flow from access_flow.ControlAcceso and
replaces the screens with console messages. TemporizadorFisico replaces only
after/after_cancel/mainloop of Tk, so no desktop is needed. It does not
simulate an interface or the GPIO.

Public interface:
    TemporizadorFisico()   after(ms, fn), after_cancel(token), destroy(), mainloop()
    ModoBotones(root)      root: a TemporizadorFisico
"""
import heapq
import itertools
import time

from access_flow import ControlAcceso

# Authorized but Equipo 1 did not open the door (see hardware.respuesta_hardware).
MENSAJES_PUERTA = {
    "abierta": "PUERTA ABIERTA: se cerrará cuando el PIR detecte el cruce.",
    "bloqueada_interbloqueo": "PUERTA BLOQUEADA: la otra puerta no está cerrada.",
    "sin_presencia": "PUERTA BLOQUEADA: la interior solo abre con alguien en la antecámara.",
    "bloqueada_alarma": "PUERTA BLOQUEADA: sistema en ALARMA (escriba 'reset' en la consola).",
    "falla_apertura": "PUERTA NO ABIERTA: falla del servo (alarma).",
}


class TemporizadorFisico:
    """Timers without Tk: physical mode does not need a desktop."""

    def __init__(self):
        self._cola = []
        self._ids = itertools.count()
        self._pendientes = set()
        self.activo = True

    def after(self, ms, funcion):
        token = next(self._ids) + 1
        self._pendientes.add(token)
        heapq.heappush(self._cola, (time.monotonic() + ms / 1000, token, funcion))
        return token

    def after_cancel(self, token):
        # Deferred cancellation: the item stays in the queue, but mainloop
        # skips it when its turn comes if it is no longer in _pendientes.
        self._pendientes.discard(token)

    def destroy(self):
        self.activo = False
        self._cola.clear()
        self._pendientes.clear()

    def mainloop(self):
        while self.activo:
            ahora = time.monotonic()
            while self._cola and self._cola[0][0] <= ahora and self.activo:
                _, token, funcion = heapq.heappop(self._cola)
                if token in self._pendientes:
                    self._pendientes.remove(token)
                    funcion()
                ahora = time.monotonic()
            time.sleep(.005)


class ModoBotones(ControlAcceso):
    """Reuses the capture and the hardware without building any window."""

    def __init__(self, root):
        self.root = root
        self.preparar_estado()
        self.hardware.crear_lock()
        self.hardware.configurar_gpio()
        self.hardware.inicializar_hardware()
        self.identificador = ""
        self.mostrar_standby()
        self.leer_botones()

    def anunciar_sistema_listo(self):
        # Equipo 1 keeps the buzzer for the alarm only: the ready notice is text.
        print("[LISTO] Acceso físico habilitado.", flush=True)

    def mostrar_standby(self):
        self.reiniciar_estado_espera()
        self._captura_fase = "identificador"
        print("[SOLO BOTONES] Esperando sensor. Botón 1 = EXTERIOR o 2 = INTERIOR; luego "
              "identificador (4 pulsaciones) y clave (4 a 6) con los botones 1 a 4. "
              f"Puerta seleccionada: {self.hardware.puerta_activa}.", flush=True)

    def mostrar_resultado(self, resultado, accionar=True):
        self._en_resultado = True
        mensajes = {
            "autorizado": "ACCESO AUTORIZADO",
            "sin_permiso": "ACCESO DENEGADO: usuario sin permiso",
            "no_reconocido": "ACCESO RECHAZADO: datos incorrectos",
            "error_sistema": "ERROR DEL SISTEMA: no se pudo validar",
        }
        print(mensajes.get(resultado, mensajes["error_sistema"]), flush=True)
        if accionar:
            resultado_puerta = self.hardware.respuesta_hardware(resultado)
            aviso = MENSAJES_PUERTA.get(resultado_puerta)
            if aviso:
                print(aviso, flush=True)
        self.programar_accion(4000, self.mostrar_standby)