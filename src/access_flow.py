"""Access flow module: the capture and validation flow shared by both modes.

ControlAcceso is the base class of InterfazControlAcceso (gui.py) and
ModoBotones (headless_mode.py). It coordinates hardware.py and
access_logic.py, and owns the capture state (method, phase, identifier,
password, timers). It knows nothing about screens: whatever must be shown is
delegated to the hooks below, which each mode implements.

Hooks that a subclass must provide:
    mostrar_standby()                       return to the waiting state
    mostrar_resultado(resultado, accionar)  show/print the result
    anunciar_sistema_listo()                system ready announcement
Optional hook:
    notificar_error_hardware(error)         default: do nothing

Requirements for the object that uses this class:
    self.root must offer after(ms, fn), after_cancel(token) and destroy()
    (a Tk root or headless_mode.TemporizadorFisico).
"""
import time
from access_logic import (
    validar_acceso_por_botones,
    validar_acceso_por_rostro,
    buscar_administrador_por_credenciales,
    obtener_administrador_activo,
    registrar_autenticacion_administrador,
    validar_acceso_movil,
)
from hardware import BOTON_PUERTA, ControlHardware, PINES_BOTONES, TIEMPO_ELEGIR
from access_dispatcher import DespachadorAcceso


class ControlAcceso:

    def preparar_estado(self):
        # Used with a window and in physical mode: both share the same rules
        # for capture, presence, exclusion and cleanup.
        self.despachador = DespachadorAcceso()
        self._resultado_movil = None
        self._comando_central = None
        self.hardware = ControlHardware(self.programar_accion)
        self.hardware.al_resultado_puerta = self._al_resultado_puerta
        self._cerrando = False
        # None: both methods available. A chosen method reserves the attempt.
        self._captura_metodo = None
        self._captura_fase = "identificador"
        self._captura_id = ""
        self._captura_clave = ""
        self._ultima_pulsacion = 0.0
        self._en_resultado = False
        self._hardware_after = None
        self._pir_after = None
        # Keeping the timers lets them be cancelled when the app closes.
        self._acciones_after = set()
        self._inicio_facial_programado = False

    @property
    def pir_activo(self):
        return self.hardware.pir.activo

    # ============ hooks ============
    def mostrar_standby(self):
        raise NotImplementedError

    def mostrar_resultado(self, resultado, accionar=True):
        raise NotImplementedError

    def anunciar_sistema_listo(self):
        raise NotImplementedError

    def notificar_error_hardware(self, error):
        pass

    # ============ closing ============
    def on_closing(self):
        if self._cerrando:
            return

        self._cerrando = True

        cerrar_facial = getattr(self, "cerrar_reconocimiento_facial", None)
        if callable(cerrar_facial):
            try:
                cerrar_facial()
            except Exception as error:
                print(
                    f"[FACIAL] Error al cerrar la ventana: {error}",
                    flush=True,
                )

        for token in [
            self._pir_after,
            self._hardware_after,
            *self._acciones_after,
        ]:
            if token:
                try:
                    self.root.after_cancel(token)
                except Exception:
                    pass

        self.hardware.cerrar_hardware()
        self.hardware.limpiar_lock()
        self.root.destroy()

    # ============ timers and state ============
    def programar_accion(self, milisegundos, funcion):
        # Schedules an action without sleeping the main loop.
        def ejecutar():
            self._acciones_after.discard(token)
            if not self._cerrando:
                funcion()
        token = self.root.after(milisegundos, ejecutar)
        self._acciones_after.add(token)

    def reiniciar_estado_espera(self):
        # Common part of every return to the waiting state. The door is not
        # touched here: Equipo 1 closes it when the PIR detects the crossing.
        if self._resultado_movil is not None:
            request_id, resultado = self._resultado_movil
            self.despachador.completar(request_id, resultado)
            self._resultado_movil = None

        self._en_resultado = False
        self._captura_metodo = None
        self._captura_id = ""
        self._captura_clave = ""
        self.hardware.pir.reiniciar()
        self.hardware.botones.reiniciar()

    def actualizar_presencia(self, ahora):
        # monotonic measures intervals without depending on system clock changes.
        ocupado = self._en_resultado or self._captura_metodo is not None
        self.hardware.pir.actualizar(ahora, ocupado, self.anunciar_sistema_listo)
        self.intentar_inicio_facial()

    def consultar_presencia_movil(self):
        """Consulta el estado móvil publicado por el controlador."""
        if self._cerrando:
            return None

        return self.hardware.pir.presencia_para_api(time.monotonic())

    def intentar_inicio_facial(self):
        """Espera un momento para permitir que se elija pantalla o botones."""
        if (
            self._cerrando
            or self._en_resultado
            or self._captura_metodo is not None
            or not self.pir_activo
            or not getattr(self, "puede_facial", False)
            or self._inicio_facial_programado
        ):
            return

        abrir = getattr(self, "iniciar_reconocimiento_facial", None)
        if not callable(abrir):
            self.puede_facial = False
            print(
                "[FACIAL] La interfaz no tiene el método para abrir el reconocedor.",
                flush=True,
            )
            return

        self._inicio_facial_programado = True
        self.root.after(2000, self._iniciar_facial_si_libre)

    def _iniciar_facial_si_libre(self, ignorar_pir=False):
        """Comprueba la cámara y abre el reconocedor si el intento sigue libre."""
        self._inicio_facial_programado = False

        if (
            self._cerrando
            or self._en_resultado
            or self._captura_metodo is not None
            or (not ignorar_pir and not self.pir_activo)
            or not getattr(self, "puede_facial", False)
        ):
            return

        abrir = getattr(self, "iniciar_reconocimiento_facial", None)
        if not callable(abrir):
            print("[FACIAL] No está disponible el método para abrir el reconocedor.", flush=True)
            return

        try:
            from camera import camara_disponible
            disponible = camara_disponible()
        except Exception as error:
            disponible = False
            mensaje = f"No se pudo comprobar la cámara: {error}"
        else:
            mensaje = "La cámara no está disponible. Puedes continuar con otro método."

        if not disponible:
            print(f"[CAMARA] {mensaje}", flush=True)
            fallo = getattr(self, "fallo_facial", None)

            if callable(fallo):
                fallo(mensaje)
            else:
                self._captura_metodo = None
            return

        self._captura_metodo = "facial"
        print("[MÉTODO] Iniciando reconocimiento facial.", flush=True)

        try:
            abrir()
        except Exception as error:
            fallo = getattr(self, "fallo_facial", None)
            if callable(fallo):
                fallo(str(error))
            else:
                self._captura_metodo = None
                print(f"[FACIAL] No se pudo abrir el reconocedor: {error}", flush=True)

    # ============ button capture ============
    def cancelar_captura_fisica(self):
        print("[CANCELADO] Tiempo sin pulsación agotado. Identificador y clave descartados.",
              flush=True)
        self.hardware.senal_captura_cancelada()
        self.mostrar_standby()

    def _al_resultado_puerta(self, resultado_puerta):
        """hardware.py informa lo que pasó físicamente con la puerta."""
        try:
            from nodo import servicio
            nodo = servicio.activo()
            if nodo is not None:
                nodo.reportar_puerta(resultado_puerta)
        except Exception as error:
            print("[PUERTA] No se pudo registrar el resultado:", error, flush=True)
        comando = getattr(self, "_comando_central", None)
        if comando is not None:
            self._comando_central = None
            self._confirmar_comando(comando, resultado_puerta)

    @staticmethod
    def _confirmar_comando_de(nodo, comando, resultado_puerta):
        try:
            nodo.confirmar_comando(comando["commandId"], resultado_puerta)
        except Exception as error:
            print("[COMANDOS] No se pudo confirmar:", error, flush=True)

    @staticmethod
    def _confirmar_comando(comando, resultado_puerta):
        try:
            from nodo import servicio
            servicio.activo().confirmar_comando(comando["commandId"], resultado_puerta)
        except Exception as error:
            print("[COMANDOS] No se pudo confirmar:", error, flush=True)

    # ------------------------------------------------ una Raspberry, dos puertas
    def elegir_puerta(self, puerta):
        """Door of the next attempt (EXTERIOR or INTERIOR).

        Chosen like in Equipo 1's program: the first button of each cycle
        (1 = exterior, 2 = interior), the selector on the screen, or the door
        that the app asks for. It is always allowed: if the other door is open,
        Equipo 1 blocks the opening (interlock) when the attempt is authorized.
        The active node changes too, so the request goes to the central server
        with that door's token.
        """
        puerta = self.hardware.elegir_puerta(puerta)
        try:
            from nodo import servicio
            if servicio.activo() is not None:
                servicio.cambiar_activa(puerta)
        except ValueError:
            pass  # proceso con un solo nodo registrado (pruebas)
        print(f"[PUERTA] {puerta}", flush=True)
        self.al_cambiar_puerta(puerta)
        return puerta

    def al_cambiar_puerta(self, puerta):
        """La pantalla lo reemplaza para mostrar la puerta seleccionada."""

    def procesar_comando_central(self):
        """v2: orden de apertura que manda el servidor central cuando autorizó
        una solicitud de la app (BPMN del Equipo 3). Solo se abre si hay
        alguien frente a la puerta y el nodo no está ocupado."""
        from nodo import servicio
        # Con dos puertas en la misma Raspberry, cada nodo recibe sus órdenes.
        nodo = next((n for n in servicio.todos()
                     if n.config.comandos.habilitado and not n.comandos.empty()), None)
        if nodo is None:
            return
        if self._en_resultado or self._captura_metodo is not None:
            return  # se atiende cuando termine el intento actual
        comando = nodo.comandos.get_nowait()
        if comando.get("type") != "open" or comando.get("door") not in (None, nodo.puerta):
            self._confirmar_comando_de(nodo, comando, "falla_apertura")
            return
        # La app pide una puerta: se selecciona. Si la otra está abierta, el
        # interbloqueo del Equipo 1 lo bloquea al intentar abrir.
        if nodo.puerta != self.hardware.puerta_activa:
            self.elegir_puerta(nodo.puerta)
        nodo.ultima_solicitud = ("app_movil", comando.get("identifier"))
        if self.consultar_presencia_movil() is not True:
            print("[COMANDOS] Apertura de la app sin presencia frente a la puerta.", flush=True)
            nodo.reportar_puerta("sin_presencia", "app_movil", comando.get("identifier"))
            self._confirmar_comando_de(nodo, comando, "sin_presencia")
            return
        self._captura_metodo = "movil"
        self.identificador = comando.get("identifier") or ""
        self._comando_central = comando
        self.mostrar_resultado("autorizado")

    def procesar_solicitud_movil(self):
        controlador_ocupado = (
            self._en_resultado
            or self._captura_metodo is not None
            or self.consultar_presencia_movil() is not True
        )
        solicitud = self.despachador.tomar(
            controlador_ocupado=controlador_ocupado
        )
        if solicitud is None:
            return

        self._captura_metodo = "movil"
        self.identificador = ""
        resultado = validar_acceso_movil(solicitud.usuario_id)
        self._resultado_movil = (solicitud.request_id, resultado)
        self.mostrar_resultado(resultado, accionar=(resultado == "autorizado"))

    def leer_botones(self):
        if self._cerrando:
            return
        try:
            ahora = time.monotonic()
            self.actualizar_presencia(ahora)
            bajos = self.hardware.botones.leer_bajos()
            pin = self.hardware.botones.detectar_pulsacion(bajos, ahora)
            # This deadline starts with the door choice and is renewed with each
            # digit; it is independent from the 4 s of retained presence. Right
            # after choosing the door there are TIEMPO_ELEGIR s (Equipo 1:
            # TIEMPO_CAPTURA) to start; between digits, 4 s as in the prototype.
            plazo = (TIEMPO_ELEGIR if self._captura_fase == "identificador"
                     and not self._captura_id else 4)
            vencio = (self._captura_metodo == "botones" and not self._en_resultado
                      and ahora - self._ultima_pulsacion >= plazo)
            if vencio:
                # Rule kept from the physical program: a 4 or 5 digit password is
                # sent when the deadline expires; with 6 it is sent immediately.
                # An incomplete identifier or a password under 4 is discarded.
                if self._captura_fase == "clave" and len(self._captura_clave) >= 4:
                    self.validar_botones()
                else:
                    self.cancelar_captura_fisica()
            elif pin is not None:
                if self._en_resultado:
                    print("[IGNORADO] Mostrando resultado.", flush=True)
                elif self._captura_metodo == "administracion":
                    print("[IGNORADO] El menú de administración está abierto.", flush=True)
                elif self._captura_metodo == "interfaz_grafica":
                    print("[IGNORADO] La pantalla está atendiendo este intento.", flush=True)
                elif self._captura_metodo == "facial":
                    # Buttons 1/2 choose the door the face will be used for.
                    puerta = BOTON_PUERTA.get(PINES_BOTONES[pin])
                    if puerta is not None:
                        self.elegir_puerta(puerta)
                    else:
                        print("[IGNORADO] El reconocimiento facial está atendiendo este intento.", flush=True)
                elif self._captura_metodo == "alternativa":
                    print("[MÉTODO] Botones seleccionados desde la alternativa facial.", flush=True)
                    self.iniciar_ciclo_botones(PINES_BOTONES[pin], ahora)
                elif self._captura_metodo is None and not self.pir_activo:
                    print("[IGNORADO] Sin presencia habilitada. Espere la estabilización y acérquese al PIR.", flush=True)
                elif self._captura_metodo is None:
                    self.iniciar_ciclo_botones(PINES_BOTONES[pin], ahora)
                else:
                    self.agregar_boton(PINES_BOTONES[pin], ahora)
            self.procesar_solicitud_movil()
            self.procesar_comando_central()
        except Exception as error:
            print("Error en hardware:", error)
            self.notificar_error_hardware(error)
            self.on_closing()
            return
        # Polling about every 20 ms; the synchronous MySQL query can delay it
        # during validation, when no more digits are accepted anyway.
        self._hardware_after = self.root.after(20, self.leer_botones)

    def iniciar_ciclo_botones(self, valor, ahora):
        """First button of a cycle: chooses the door, as in Equipo 1's program
        (1 = exterior, 2 = interior). Buttons 3 and 4 only play error.wav and
        the node keeps waiting for the door. It is not a digit."""
        puerta = BOTON_PUERTA.get(valor)
        if puerta is None:
            opciones = ", ".join(f"{b} = {p.lower()}" for b, p in BOTON_PUERTA.items())
            print(f"[PUERTA] Botón {valor}: primero elija puerta ({opciones}).", flush=True)
            self.hardware.senal_error()
            if self._captura_metodo == "alternativa":
                self._alternativas_desde = time.monotonic()
            return
        self._captura_metodo = "botones"
        self._captura_fase = "identificador"
        self._captura_id = self._captura_clave = ""
        self._ultima_pulsacion = ahora
        self.elegir_puerta(puerta)
        print(f"[MÉTODO] Botones, puerta {puerta}. Capture 4 dígitos de identificador "
              "(botones 1 a 4).", flush=True)

    def agregar_boton(self, valor, ahora):
        print(f"[ACEPTADO] Pulsación; campo: {self._captura_fase}", flush=True)
        self._ultima_pulsacion = ahora
        if self._captura_fase == "identificador":
            self._captura_id += valor
            print(f"[IDENTIFICADOR] {self._captura_id} ({len(self._captura_id)}/4)", flush=True)
            # The phase changes after saving the fourth digit: that same button
            # is NOT reused as the first digit of the password.
            if len(self._captura_id) == 4:
                self._captura_fase = "clave"
                print("[CLAVE] Identificador completo. La SIGUIENTE pulsación inicia la clave.", flush=True)
        else:
            self._captura_clave += valor
            print("Dígitos de clave capturados:", len(self._captura_clave))
            if len(self._captura_clave) == 6:
                self.validar_botones()

    def validar_botones(self):
        identificador = self._captura_id
        clave = self._captura_clave

        mostrar_menu = getattr(self, "mostrar_menu_administrador", None)
        if callable(mostrar_menu):
            administrador = buscar_administrador_por_credenciales(
                identificador,
                clave,
            )

            if administrador is not None:
                self.identificador = administrador["nombre"]
                self._captura_id = ""
                self._captura_clave = ""

                if self._abrir_menu_admin(
                    administrador["id_usuario"],
                    "botones",
                ):
                    return

        self.identificador = identificador
        resultado = validar_acceso_por_botones(identificador, clave)
        self._captura_id = ""
        self._captura_clave = ""
        self.mostrar_resultado(resultado)

    # ============ facial identification ============
    def procesar_identificacion_facial(self, id_usuario):
        """Procesa el usuario identificado y muestra el resultado de acceso."""
        if self._en_resultado or self._captura_metodo not in (None, "facial"):
            print("[IGNORADO] Hay otra operación en curso.", flush=True)
            return False

        if self._captura_metodo is None and not self.pir_activo:
            print("[IGNORADO] Sin presencia habilitada.", flush=True)
            return False

        self._captura_metodo = "facial"
        self.identificador = ""

        if id_usuario is not None:
            try:
                from scripts_db.db_conexion import obtener_permisos_por_usuario

                usuario = obtener_permisos_por_usuario(id_usuario)
                self.identificador = (
                    usuario.get("nombre") if usuario else None
                ) or f"Usuario {id_usuario}"
            except Exception as error:
                print(f"[FACIAL] No se pudo consultar el nombre: {error}", flush=True)
                self.identificador = f"Usuario {id_usuario}"

        print("[MÉTODO] Rostro.", flush=True)

        mostrar_menu = getattr(self, "mostrar_menu_administrador", None)
        if id_usuario is not None and callable(mostrar_menu):
            administrador = obtener_administrador_activo(id_usuario)

            if administrador is not None:
                self.identificador = administrador["nombre"]
                if self._abrir_menu_admin(id_usuario, "facial"):
                    return True
                
        resultado = validar_acceso_por_rostro(id_usuario)

        if resultado == "no_reconocido":
            mostrar_alternativas = getattr(self, "mostrar_alternativas_facial", None)

            if callable(mostrar_alternativas):
                mostrar_alternativas(
                    "Rostro no reconocido. Usa la interfaz o los botones físicos.",
                    resultado=resultado,
                )
                return True

        self.mostrar_resultado(resultado)
        return True

    def _abrir_menu_admin(self, id_usuario, mecanismo):
        """Abre el menú administrativo sin mostrar resultado de puerta ni mover el servo."""
        mostrar_menu = getattr(self, "mostrar_menu_administrador", None)

        # El modo sin interfaz no puede mostrar el menú gráfico.
        if not callable(mostrar_menu):
            return False

        self._captura_metodo = "administracion"
        self._captura_id = ""
        self._captura_clave = ""

        if not registrar_autenticacion_administrador(id_usuario, mecanismo):
            self.mostrar_resultado("error_sistema")
            return True

        mostrar_menu(id_usuario)
        return True

    def reintentar_reconocimiento_facial(self):
        """Reabre el reconocimiento solo si el usuario lo solicita."""
        if (
            self._cerrando
            or self._en_resultado
            or self._captura_metodo != "alternativa"
        ):
            return

        self._captura_metodo = None
        self._inicio_facial_programado = False
        self._iniciar_facial_si_libre(ignorar_pir=True)    