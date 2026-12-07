"""GUI module: the Tkinter screens of the access control system.

Flow: Standby -> Role selection -> Login -> Validation -> Result -> Standby.
An administrator goes from the login (screen, buttons or face) to the
administration panel: users (create, register or replace the face, delete the
face, delete or reactivate the user) and the log of this Raspberry.

InterfazControlAcceso only draws screens and reacts to them. Capture, presence
and hardware are inherited from access_flow.ControlAcceso and reached through
self.hardware; validation comes from access_logic; the administration data
comes from scripts_db.gestion_admin and nodo.historial.

Layout for the 800x480 screen of the Raspberry (works with a mouse, a keyboard
or a touch screen):

    +-----------------------------------------------------------------+
    | CONTROL DE ACCESO      [ PUERTA EXTERIOR ]   ● En línea  12:30 |  header
    +-----------------------------------------------------------------+
    |                                                                 |
    |                         current screen                          |  main_frame
    |                                                                 |
    +-----------------------------------------------------------------+

Tkinter is optional so the program can start without a desktop: when it is
missing, tk, ttk and messagebox are None and Main_code.py uses physical mode.
"""
try:
    import tkinter as tk
    from tkinter import ttk, messagebox
except ImportError:
    tk = ttk = messagebox = None
import atexit
import time
from datetime import datetime

from access_flow import ControlAcceso
from access_logic import (buscar_administrador_por_credenciales, validar_acceso_por_rol,
                          validar_apertura_administrador)
from hardware import BOTON_PUERTA, PIR_PIN, PINES_BOTONES


# Authorized, but Equipo 1 did not open the door (hardware.respuesta_hardware).
# The sounds (exito/error/fallo.wav) are played by Equipo 1's Bocina.
PUERTA_NO_ABIERTA = {
    "bloqueada_interbloqueo": "La otra puerta no está cerrada.\nEspere a que se cierre.",
    "sin_presencia": "La puerta interior solo abre\ncon alguien en la antecámara.",
    "bloqueada_alarma": "Sistema en ALARMA.\nAvise a mantenimiento.",
    "falla_apertura": "No se pudo abrir la puerta.",
}


TIEMPO_MINIMO_ALTERNATIVAS = 10
# Seconds without touching the screen before going back to standby.
INACTIVIDAD_LOGIN_S = 60
INACTIVIDAD_ADMIN_S = 120
DURACION_RESULTADO_MS = 4000

# Digits of the physical buttons (1 to 4): the accounts must work with them.
DIGITOS = "".join(sorted(set(PINES_BOTONES.values()))) if isinstance(
    PINES_BOTONES, dict) and PINES_BOTONES else "1234"
LARGO_ID = 4
LARGO_CLAVE = 6

FUENTE = "Helvetica"

# Palette (contrast checked for white text on the colored backgrounds).
COLOR = {
    "fondo": "#eef2f6",
    "tarjeta": "#ffffff",
    "borde": "#d5dde6",
    "encabezado": "#0f2742",
    "primario": "#1a5490",
    "primario_activo": "#13406e",
    "exito": "#1e8449",
    "peligro": "#c0392b",
    "aviso": "#b9770e",
    "texto": "#1f2d3d",
    "tenue": "#5d6d7e",
    "neutro": "#7f8c8d",
    "seleccion": "#d6e4f5",
}

ROLES_PANTALLA = (
    ("general", "Usuario general", "Entrar por la puerta"),
    ("technical", "Servicio técnico", "Mantenimiento"),
    ("admin", "Administrador", "Usuarios y bitácora"),
)

METODOS = {
    "botones": "Botones",
    "interfaz_grafica": "Pantalla",
    "facial": "Rostro",
    "app_movil": "App móvil",
}

RESULTADOS = {
    "autorizado": "Autorizado",
    "sin_permiso": "Sin permiso",
    "no_reconocido": "No reconocido",
    "error_sistema": "Error del sistema",
    "abierta": "Puerta abierta",
    "bloqueada_interbloqueo": "Bloqueada (interbloqueo)",
    "sin_presencia": "Bloqueada (sin presencia)",
    "bloqueada_alarma": "Bloqueada (alarma)",
    "falla_apertura": "Falla de apertura",
}

ACCIONES_ADMIN = {
    "alta_usuario": "Alta de usuario",
    "baja_usuario": "Baja de usuario",
    "borrado_usuario": "Usuario eliminado",
    "reactivacion": "Usuario reactivado",
    "borrado_rostro": "Rostro eliminado",
    "registro_rostro": "Rostro registrado",
    "inicio_admin": "Inicio de sesión",
    "fin_admin": "Fin de sesión",
    "apertura_admin": "Apertura de puerta",
    "servidor_central": "Servidor central",
}

TIPOS_BITACORA = (("Todo", None), ("Accesos", "acceso"), ("Puerta", "puerta"),
                  ("Administración", "admin"))
PERIODOS = (("Hoy", 1), ("Últimos 7 días", 7), ("Últimos 30 días", 30), ("Todo", None))


def _resultado_etiqueta(resultado):
    """Tag of a log row: colors it by outcome."""
    if resultado in ("autorizado", "abierta"):
        return "ok"
    if resultado in ("sin_permiso", "no_reconocido"):
        return "denegado"
    if resultado:
        return "falla"
    return ""


class InterfazControlAcceso(ControlAcceso):
    """Graphical interface for the local access control system."""
    puede_facial = True
    ventana_facial = None
    ventana_registro_rostro = None
    id_administrador_actual = None
    nombre_administrador = None
    _inactividad_after = None
    _reloj_after = None
    _cuenta_after = None
    _botones_puerta = None

    def __init__(self, root):
        self.root = root
        self.root.title("Control de Acceso")
        self.root.geometry("800x480")  # Typical Raspberry Pi resolution
        self.root.minsize(760, 460)
        self.root.configure(bg=COLOR["fondo"])

        self.preparar_estado()
        # Reserve the hardware before configuring pins.
        self.hardware.crear_lock()

        self.hardware.configurar_gpio()
        print(f"Sensor PIR configurado en GPIO {PIR_PIN}")

        self.hardware.inicializar_hardware()

        # Release the lock when closing
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        atexit.register(self.hardware.limpiar_lock)

        # State variables
        self.rol_seleccionado = None
        self.identificador = ""
        self.contrasena = ""
        self.timeout_pir = 30  # seconds to choose an alternate method
        self._alternativas_desde = 0.0
        self._usuarios_admin = []

        # Kept for compatibility with code that reads the old color names.
        self.COLOR_PRIMARY = COLOR["primario"]
        self.COLOR_SUCCESS = COLOR["exito"]
        self.COLOR_DANGER = COLOR["peligro"]
        self.COLOR_WARNING = COLOR["aviso"]
        self.COLOR_BG = COLOR["fondo"]
        self.COLOR_TEXT = COLOR["texto"]

        self._crear_estilos()
        self._crear_encabezado()

        # Content of the current screen
        self.main_frame = ttk.Frame(root, style="Fondo.TFrame")
        self.main_frame.pack(fill=tk.BOTH, expand=True)

        # Any touch or key renews the inactivity deadline of the screen.
        self.root.bind_all("<Any-KeyPress>", self._rearmar_inactividad, add="+")
        self.root.bind_all("<Any-ButtonPress>", self._rearmar_inactividad, add="+")

        # Start on the standby screen
        self.mostrar_standby()
        self._actualizar_reloj()
        self.leer_botones()

    # ============ look ============
    def _crear_estilos(self):
        estilo = ttk.Style(self.root)
        try:
            estilo.theme_use("clam")  # the only built-in theme that takes colors
        except tk.TclError:
            pass

        estilo.configure(".", font=(FUENTE, 12), background=COLOR["fondo"],
                         foreground=COLOR["texto"])
        estilo.configure("Fondo.TFrame", background=COLOR["fondo"])
        estilo.configure("Tarjeta.TFrame", background=COLOR["tarjeta"],
                         relief="solid", borderwidth=1, bordercolor=COLOR["borde"])
        estilo.configure("Encabezado.TFrame", background=COLOR["encabezado"])

        estilo.configure("TLabel", background=COLOR["fondo"], foreground=COLOR["texto"])
        estilo.configure("Titulo.TLabel", font=(FUENTE, 22, "bold"),
                         foreground=COLOR["primario"])
        estilo.configure("Subtitulo.TLabel", font=(FUENTE, 13), foreground=COLOR["tenue"])
        estilo.configure("Tenue.TLabel", font=(FUENTE, 11), foreground=COLOR["tenue"])
        estilo.configure("Error.TLabel", font=(FUENTE, 11, "bold"),
                         foreground=COLOR["peligro"])
        estilo.configure("Exito.TLabel", font=(FUENTE, 11, "bold"),
                         foreground=COLOR["exito"])
        estilo.configure("Campo.TLabel", font=(FUENTE, 12, "bold"))
        estilo.configure("Tarjeta.TLabel", background=COLOR["tarjeta"])
        estilo.configure("TarjetaTenue.TLabel", background=COLOR["tarjeta"],
                         foreground=COLOR["tenue"], font=(FUENTE, 11))
        estilo.configure("Encabezado.TLabel", background=COLOR["encabezado"],
                         foreground="white", font=(FUENTE, 13, "bold"))
        estilo.configure("EncabezadoTenue.TLabel", background=COLOR["encabezado"],
                         foreground="#aab7c4", font=(FUENTE, 11))
        estilo.configure("Pildora.TLabel", background=COLOR["primario"],
                         foreground="white", font=(FUENTE, 12, "bold"), padding=(12, 3))
        estilo.configure("PuertaGrande.TLabel", font=(FUENTE, 20, "bold"),
                         foreground=COLOR["primario"])

        def boton(nombre, fondo, activo, texto="white", fuente=(FUENTE, 12, "bold"),
                  relleno=(16, 9)):
            estilo.configure(nombre, background=fondo, foreground=texto, font=fuente,
                             padding=relleno, borderwidth=0, focusthickness=0,
                             anchor="center")
            estilo.map(nombre,
                       background=[("disabled", "#c8d0d8"), ("pressed", activo),
                                   ("active", activo)],
                       foreground=[("disabled", "#f4f6f8")])

        boton("Primario.TButton", COLOR["primario"], COLOR["primario_activo"])
        boton("Exito.TButton", COLOR["exito"], "#176a3a")
        boton("Peligro.TButton", COLOR["peligro"], "#962d22")
        boton("Secundario.TButton", "#dfe6ee", "#c9d3de", texto=COLOR["texto"],
              fuente=(FUENTE, 12))
        boton("Tecla.TButton", COLOR["tarjeta"], COLOR["seleccion"], texto=COLOR["texto"],
              fuente=(FUENTE, 18, "bold"), relleno=(10, 8))
        boton("Rol.TButton", COLOR["tarjeta"], COLOR["seleccion"], texto=COLOR["primario"],
              fuente=(FUENTE, 14, "bold"), relleno=(10, 22))
        estilo.configure("Rol.TButton", wraplength=200, justify="center")
        boton("TeclaChica.TButton", COLOR["tarjeta"], COLOR["seleccion"],
              texto=COLOR["texto"], fuente=(FUENTE, 13), relleno=(10, 12))
        boton("PuertaActiva.TButton", COLOR["primario"], COLOR["primario_activo"],
              relleno=(14, 7))
        boton("Puerta.TButton", "#dfe6ee", "#c9d3de", texto=COLOR["texto"],
              fuente=(FUENTE, 12), relleno=(14, 7))

        estilo.configure("TEntry", padding=6)
        estilo.configure("TNotebook", background=COLOR["fondo"], borderwidth=0)
        estilo.configure("TNotebook.Tab", font=(FUENTE, 12, "bold"), padding=(18, 6))
        estilo.map("TNotebook.Tab",
                   background=[("selected", COLOR["tarjeta"])],
                   foreground=[("selected", COLOR["primario"])])
        estilo.configure("Treeview", font=(FUENTE, 11), rowheight=24,
                         background=COLOR["tarjeta"], fieldbackground=COLOR["tarjeta"])
        estilo.configure("Treeview.Heading", font=(FUENTE, 11, "bold"),
                         background="#dfe6ee")
        estilo.map("Treeview", background=[("selected", COLOR["primario"])],
                   foreground=[("selected", "white")])
        estilo.configure("TCheckbutton", font=(FUENTE, 12))
        estilo.configure("Tarjeta.TCheckbutton", font=(FUENTE, 12), background=COLOR["tarjeta"])
        estilo.map("Tarjeta.TCheckbutton", background=[("active", COLOR["tarjeta"])])

    def _crear_encabezado(self):
        """Bar that stays on every screen: door, connection and time."""
        barra = ttk.Frame(self.root, style="Encabezado.TFrame", padding=(14, 8))
        barra.pack(fill=tk.X, side=tk.TOP)
        ttk.Label(barra, text="CONTROL DE ACCESO", style="Encabezado.TLabel").pack(
            side=tk.LEFT)
        self.reloj_label = ttk.Label(barra, style="Encabezado.TLabel")
        self.reloj_label.pack(side=tk.RIGHT)
        self.conexion_label = ttk.Label(barra, style="EncabezadoTenue.TLabel")
        self.conexion_label.pack(side=tk.RIGHT, padx=(0, 16))
        self.puerta_label = ttk.Label(barra, text=self._texto_puerta(),
                                      style="Pildora.TLabel")
        self.puerta_label.pack(side=tk.LEFT, padx=(18, 0))

    def _actualizar_reloj(self):
        try:
            self.reloj_label.config(text=datetime.now().strftime("%H:%M"))
            en_linea = self._en_linea()
            if en_linea is None:
                self.conexion_label.config(text="")
            else:
                self.conexion_label.config(
                    text="● En línea" if en_linea else "● Sin conexión",
                    foreground="#58d68d" if en_linea else "#f5b041")
        except tk.TclError:
            return  # the window is closing
        self._reloj_after = self.root.after(1000, self._actualizar_reloj)

    @staticmethod
    def _en_linea():
        try:
            from nodo import servicio
            nodo = servicio.activo()
            return None if nodo is None else bool(nodo.en_linea)
        except Exception:
            return None

    # ============ small screen helpers ============
    def _pantalla(self, padding=(28, 18)):
        frame = ttk.Frame(self.main_frame, style="Fondo.TFrame", padding=padding)
        frame.pack(fill=tk.BOTH, expand=True)
        return frame

    @staticmethod
    def _titulo(parent, texto, subtitulo=None, pady=(0, 14)):
        ttk.Label(parent, text=texto, style="Titulo.TLabel").pack(
            pady=(0, 2 if subtitulo else pady[1]))
        if subtitulo:
            ttk.Label(parent, text=subtitulo, style="Subtitulo.TLabel",
                      justify=tk.CENTER).pack(pady=(0, pady[1]))

    # ============ inactivity ============
    def _rearmar_inactividad(self, _evento=None):
        """Renews the deadline of the login and administration screens."""
        if getattr(self, "_cerrando", False):
            return
        espera = {"interfaz_grafica": INACTIVIDAD_LOGIN_S,
                  "administracion": INACTIVIDAD_ADMIN_S}.get(self._captura_metodo)
        self._cancelar("_inactividad_after")
        if espera is None or self._en_resultado:
            return
        self._inactividad_after = self.root.after(espera * 1000, self._vencer_inactividad)

    def _vencer_inactividad(self):
        self._inactividad_after = None
        if self._cerrando:
            return
        if self._captura_metodo == "administracion":
            if self.ventana_registro_rostro is not None:
                self._rearmar_inactividad()  # the face capture is still running
                return
            print("[ADMIN] Sesión cerrada por inactividad.", flush=True)
            self.cerrar_sesion_admin("inactividad")
        elif self._captura_metodo == "interfaz_grafica" and not self._en_resultado:
            print("[INTERFAZ] Regreso a espera por inactividad.", flush=True)
            self.mostrar_standby()

    def _cancelar(self, atributo):
        token = getattr(self, atributo, None)
        if token is not None:
            try:
                self.root.after_cancel(token)
            except Exception:
                pass
            setattr(self, atributo, None)

    def on_closing(self):
        for atributo in ("_inactividad_after", "_reloj_after", "_cuenta_after"):
            self._cancelar(atributo)
        super().on_closing()

    # ============ hooks required by ControlAcceso ============
    def anunciar_sistema_listo(self):
        # Equipo 1 keeps the buzzer for the alarm only.
        self.root.deiconify()
        self.root.lift()

    def notificar_error_hardware(self, error):
        if messagebox is not None:
            messagebox.showerror("Error de hardware", str(error))

    # ============ standby and presence ============
    def _texto_puerta(self):
        return f"PUERTA {self.hardware.puerta_activa}"

    def al_cambiar_puerta(self, puerta):
        # The door can change in the middle of an attempt (first button, the
        # selector or the app): only the labels are updated, the screen stays.
        for nombre in ("puerta_label", "puerta_grande_label"):
            etiqueta = getattr(self, nombre, None)
            if etiqueta is None:
                continue
            try:
                etiqueta.config(text=self._texto_puerta())
            except Exception:
                setattr(self, nombre, None)  # it belonged to a screen already closed
        self._marcar_puerta_activa()

    def _marcar_puerta_activa(self):
        for puerta, boton in (self._botones_puerta or {}).items():
            try:
                boton.config(style="PuertaActiva.TButton"
                             if puerta == self.hardware.puerta_activa else "Puerta.TButton")
            except Exception:
                pass

    def mostrar_standby(self):
        """Initial screen with the PIR sensor - Wireframe: 01_standby.png"""
        self.limpiar_frame()
        self.reiniciar_estado_espera()
        self._cancelar("_inactividad_after")

        frame = self._pantalla(padding=(28, 26))

        self.puerta_grande_label = ttk.Label(frame, text=self._texto_puerta(),
                                             style="PuertaGrande.TLabel")
        self.puerta_grande_label.pack(pady=(4, 10))

        # Visual activity indicator
        self.pir_canvas = tk.Canvas(frame, width=130, height=130, bg=COLOR["fondo"],
                                    highlightthickness=0)
        self.pir_canvas.pack(pady=(4, 6))
        self.pir_halo = self.pir_canvas.create_oval(5, 5, 125, 125, fill=COLOR["fondo"],
                                                    outline="")
        self.pir_circulo = self.pir_canvas.create_oval(25, 25, 105, 105, fill="#c8d0d8",
                                                       outline="")

        # PIR status
        self.pir_label = ttk.Label(frame, text="Detectando presencia…",
                                   font=(FUENTE, 18, "bold"), foreground=COLOR["aviso"])
        self.pir_label.pack(pady=(6, 4))

        # Instruction (updated when movement is detected)
        self.instruccion_label = ttk.Label(frame, text="Acérquese para comenzar",
                                           style="Subtitulo.TLabel", justify=tk.CENTER)
        self.instruccion_label.pack(pady=(0, 14))

        self.boton_comenzar = ttk.Button(frame, text="Usar la pantalla",
                                         style="Primario.TButton",
                                         command=lambda: self.validar_entrada_space(None))
        self.boton_comenzar.pack(ipadx=20)

        puertas = ", ".join(f"{b} = {p.lower()}" for b, p in BOTON_PUERTA.items())
        ttk.Label(frame, text=f"Con los botones: primero la puerta ({puertas}), "
                              "luego identificador y clave",
                  style="Tenue.TLabel").pack(side=tk.BOTTOM, pady=(10, 0))

        # Space key (only works while the PIR is active)
        self.root.bind("<space>", self.validar_entrada_space)

        # Start reading the PIR sensor
        self.leer_pir()

    def actualizar_presencia(self, ahora):
        super().actualizar_presencia(ahora)
        if self._captura_metodo != "alternativa":
            return

        transcurrido = ahora - self._alternativas_desde
        if transcurrido >= self.timeout_pir:
            print("[ALTERNATIVAS] Regreso a espera por inactividad.", flush=True)
        elif (
            transcurrido >= TIEMPO_MINIMO_ALTERNATIVAS
            and self.hardware.pir.presencia_para_api(ahora) is not True
        ):
            print("[ALTERNATIVAS] Regreso a espera por presencia vencida.", flush=True)
        else:
            return

        self.volver_a_espera_desde_alternativa()

    @staticmethod
    def _puntos(capturados, total):
        return "●" * capturados + "○" * max(total - capturados, 0)

    def leer_pir(self):
        """Updates the screen using the same retained presence as the buttons."""
        self.actualizar_presencia(time.monotonic())

        if self._captura_metodo == "botones":
            # The person is typing with the physical buttons: show the progress.
            self.pir_canvas.itemconfig(self.pir_circulo, fill=COLOR["primario"])
            self.pir_canvas.itemconfig(self.pir_halo, fill=COLOR["seleccion"])
            self.pir_label.config(text="Ingresando con botones", foreground=COLOR["primario"])
            if self._captura_fase == "identificador":
                texto = f"Identificador  {self._puntos(len(self._captura_id), LARGO_ID)}"
            else:
                texto = (f"Identificador  {self._puntos(LARGO_ID, LARGO_ID)}\n"
                         f"Clave  {self._puntos(len(self._captura_clave), LARGO_CLAVE)}")
            self.instruccion_label.config(text=texto, foreground=COLOR["texto"])
            self.boton_comenzar.state(["disabled"])
        elif self.pir_activo:
            self.pir_canvas.itemconfig(self.pir_circulo, fill=COLOR["exito"])
            self.pir_canvas.itemconfig(self.pir_halo, fill="#d4efdf")
            self.pir_label.config(text="Presencia detectada", foreground=COLOR["exito"])
            self.instruccion_label.config(
                text="Mire a la cámara: el reconocimiento facial inicia en 2 s\n"
                     "o toque «Usar la pantalla» (tecla ESPACIO) o presione un botón",
                foreground=COLOR["texto"])
            self.boton_comenzar.state(["!disabled"])
        else:
            self.pir_canvas.itemconfig(self.pir_circulo, fill="#c8d0d8")
            self.pir_canvas.itemconfig(self.pir_halo, fill=COLOR["fondo"])
            self.pir_label.config(text="Detectando presencia…", foreground=COLOR["aviso"])
            self.instruccion_label.config(text="Acérquese para comenzar",
                                          foreground=COLOR["tenue"])
            self.boton_comenzar.state(["disabled"])

        # Keep reading every 500 ms
        self._pir_after = self.root.after(500, self.leer_pir)

    def validar_entrada_space(self, event):
        if self._captura_metodo in (
            "botones",
            "facial",
            "alternativa",
            "administracion",
        ) or self._en_resultado:
            return "break"

        self.actualizar_presencia(time.monotonic())
        if not self.pir_activo:
            self.pir_label.config(text="Acérquese, por favor", foreground=COLOR["peligro"])
            return "break"

        self._captura_metodo = "interfaz_grafica"
        print("[MÉTODO] Pantalla seleccionada; botones físicos en espera.", flush=True)
        self.mostrar_seleccion_rol()
        return "break"

    # ============ facial recognition ============
    def iniciar_reconocimiento_facial(self):
        from reconocimiento_facial.reconocer_rostro import abrir_reconocimiento
        self.ventana_facial = abrir_reconocimiento(
            self.root,
            callback_identificacion=self.procesar_identificacion_facial,
            callback_cancelacion=self.cancelar_facial,
            callback_error=self.fallo_facial,
            callback_alternativa=self.usar_otro_metodo,
        )

    def cerrar_reconocimiento_facial(self):
        if self.ventana_facial is not None:
            self.ventana_facial.cerrar()

    # ============ role selection ============
    def mostrar_seleccion_rol(self):
        """Role selection screen - Wireframe: 02_login_user.png"""
        self.limpiar_frame()
        self._rearmar_inactividad()

        frame = self._pantalla()
        self._titulo(frame, "¿Cómo desea ingresar?", "Elija su tipo de usuario")

        tarjetas = ttk.Frame(frame, style="Fondo.TFrame")
        tarjetas.pack(fill=tk.X, pady=(0, 16))
        for columna, (rol, nombre, descripcion) in enumerate(ROLES_PANTALLA):
            ttk.Button(tarjetas, text=f"{nombre}\n{descripcion}", style="Rol.TButton",
                       command=lambda r=rol: self.seleccionar_rol(r)).grid(
                row=0, column=columna, padx=6, sticky="nsew")
            tarjetas.grid_columnconfigure(columna, weight=1, uniform="rol")

        # Door of this attempt (the screen equivalent of buttons 1 / 2).
        puertas = ttk.Frame(frame, style="Fondo.TFrame")
        puertas.pack(pady=(4, 0))
        ttk.Label(puertas, text="Puerta:", style="Campo.TLabel").pack(side=tk.LEFT, padx=(0, 8))
        self._botones_puerta = {}
        for puerta in BOTON_PUERTA.values():
            boton = ttk.Button(puertas, text=puerta.capitalize(), style="Puerta.TButton",
                               command=lambda p=puerta: self.elegir_puerta(p))
            boton.pack(side=tk.LEFT, padx=4)
            self._botones_puerta[puerta] = boton
        self._marcar_puerta_activa()

        ttk.Button(frame, text="← Volver", style="Secundario.TButton",
                   command=self.mostrar_standby).pack(side=tk.BOTTOM, anchor="w")

    def seleccionar_rol(self, rol):
        """Stores the selected role and moves on"""
        self._captura_metodo = "interfaz_grafica"
        self.rol_seleccionado = rol
        self.mostrar_login()

    # ============ login and validation from the screen ============
    def mostrar_login(self):
        """Login screen by role - Wireframes: 03, 04, 05"""
        self.limpiar_frame()
        self._rearmar_inactividad()
        nombre_rol = next((n for r, n, _ in ROLES_PANTALLA if r == self.rol_seleccionado),
                          "Usuario")

        frame = self._pantalla(padding=(28, 12))
        self._titulo(frame, f"Ingreso · {nombre_rol}",
                     f"Identificador de {LARGO_ID} dígitos y clave de {LARGO_CLAVE}",
                     pady=(0, 8))

        cuerpo = ttk.Frame(frame, style="Fondo.TFrame")
        cuerpo.pack(fill=tk.BOTH, expand=True)

        # Left: the form
        formulario = ttk.Frame(cuerpo, style="Fondo.TFrame")
        formulario.pack(side=tk.LEFT, fill=tk.Y, padx=(10, 24))

        ttk.Label(formulario, text="Identificador", style="Campo.TLabel").pack(anchor="w")
        self.entry_id = ttk.Entry(formulario, font=(FUENTE, 20), width=12)
        self.entry_id.pack(anchor="w", pady=(2, 10))

        ttk.Label(formulario, text="Clave", style="Campo.TLabel").pack(anchor="w")
        fila_clave = ttk.Frame(formulario, style="Fondo.TFrame")
        fila_clave.pack(anchor="w", pady=(2, 4))
        self.entry_pass = ttk.Entry(fila_clave, font=(FUENTE, 20), width=12, show="•")
        self.entry_pass.pack(side=tk.LEFT)
        mostrar = tk.BooleanVar(value=False)
        ttk.Checkbutton(fila_clave, text="Ver", variable=mostrar,
                        command=lambda: self.entry_pass.config(
                            show="" if mostrar.get() else "•")).pack(side=tk.LEFT, padx=8)

        self.login_error = ttk.Label(formulario, text="", style="Error.TLabel",
                                     wraplength=300)
        self.login_error.pack(anchor="w", pady=(4, 6))

        acciones = ttk.Frame(formulario, style="Fondo.TFrame")
        acciones.pack(anchor="w", pady=(4, 0))
        ttk.Button(acciones, text="Ingresar", style="Exito.TButton",
                   command=self.validar_login).pack(side=tk.LEFT)
        ttk.Button(acciones, text="Cancelar", style="Secundario.TButton",
                   command=self.mostrar_seleccion_rol).pack(side=tk.LEFT, padx=10)

        # Right: keypad with the digits of the physical buttons (touch screen)
        self._crear_teclado(cuerpo).pack(side=tk.RIGHT, padx=(0, 10), anchor="n")

        self._campo_activo = self.entry_id
        for entrada in (self.entry_id, self.entry_pass):
            entrada.bind("<FocusIn>", lambda e, w=entrada: setattr(self, "_campo_activo", w))
        self.entry_id.bind("<KeyRelease>", self._avanzar_si_completo)
        self.entry_id.bind("<Return>", lambda e: self.entry_pass.focus_set())
        self.entry_pass.bind("<Return>", lambda e: self.validar_login())
        self.entry_id.focus_set()

    def _crear_teclado(self, parent):
        teclado = ttk.Frame(parent, style="Tarjeta.TFrame", padding=12)
        teclas = list(DIGITOS) + ["⌫", "Borrar"]
        for i, tecla in enumerate(teclas):
            if tecla == "⌫":
                comando = self._tecla_borrar
            elif tecla == "Borrar":
                comando = self._tecla_limpiar
            else:
                comando = lambda d=tecla: self._tecla_digito(d)
            estilo = "Tecla.TButton" if len(tecla) == 1 else "TeclaChica.TButton"
            ttk.Button(teclado, text=tecla, style=estilo, width=6,
                       command=comando).grid(row=i // 2, column=i % 2, padx=5, pady=5,
                                             ipady=4, sticky="nsew")
        return teclado

    def _tecla_digito(self, digito):
        campo = getattr(self, "_campo_activo", None) or self.entry_id
        limite = LARGO_ID if campo is self.entry_id else LARGO_CLAVE
        if len(campo.get()) < limite:
            campo.insert(tk.END, digito)
        self.login_error.config(text="")
        self._avanzar_si_completo()
        self._campo_activo.focus_set()

    def _tecla_borrar(self):
        campo = getattr(self, "_campo_activo", None) or self.entry_id
        texto = campo.get()
        if texto:
            campo.delete(len(texto) - 1, tk.END)
        campo.focus_set()

    def _tecla_limpiar(self):
        campo = getattr(self, "_campo_activo", None) or self.entry_id
        campo.delete(0, tk.END)
        campo.focus_set()

    def _avanzar_si_completo(self, _evento=None):
        if (getattr(self, "_campo_activo", None) is self.entry_id
                and len(self.entry_id.get()) >= LARGO_ID):
            self._campo_activo = self.entry_pass
            self.entry_pass.focus_set()

    def validar_login(self):
        """Validates the credentials against the database"""
        if self._captura_metodo == "botones" or self._en_resultado:
            return
        self.identificador = self.entry_id.get().strip()
        self.contrasena = self.entry_pass.get()

        # Basic validation, shown next to the fields
        if not self.identificador or not self.contrasena:
            self.login_error.config(text="Escriba el identificador y la clave.")
            (self.entry_id if not self.identificador else self.entry_pass).focus_set()
            return

        resultado = validar_acceso_por_rol(
            self.identificador, self.contrasena, self.rol_seleccionado
        )

        if self.rol_seleccionado == "admin" and resultado == "autorizado":
            administrador = buscar_administrador_por_credenciales(
                self.identificador, self.contrasena)
            self.contrasena = ""
            if administrador is None:
                self.mostrar_resultado("error_sistema", accionar=False)
                return
            self._metodo_admin = "interfaz_grafica"
            self.mostrar_menu_administrador(administrador["id_usuario"],
                                            administrador.get("nombre"))
            return

        self.contrasena = ""
        self.mostrar_resultado(resultado)

    # ============ result shared by every method ============
    def mostrar_resultado(self, resultado, accionar=True, al_finalizar=None):
        """Shows the validation result - Wireframes: 06, 07"""
        self._en_resultado = True
        self._cancelar("_inactividad_after")
        resultado_puerta = None
        if accionar:
            resultado_puerta = self.hardware.respuesta_hardware(resultado)
        self.limpiar_frame()

        nombre = self.identificador or ""
        resultados = {
            "autorizado": (COLOR["exito"], "✓", "ACCESO CONCEDIDO",
                           f"Bienvenido(a), {nombre}" if nombre else "Puede pasar"),
            "sin_permiso": (COLOR["peligro"], "✕", "ACCESO DENEGADO",
                            "No tiene permiso para esta puerta"),
            "no_reconocido": (COLOR["peligro"], "✕", "ACCESO DENEGADO",
                              "Identificador o clave incorrectos"),
            "error_sistema": (COLOR["aviso"], "!", "NO SE PUDO VALIDAR",
                              "Falla técnica, no es un rechazo.\nIntente de nuevo o "
                              "use otro método."),
        }
        color, simbolo, titulo, mensaje = resultados.get(resultado,
                                                         resultados["no_reconocido"])

        # Authorized but Equipo 1 did not open the door (interlock, presence,
        # alarm or servo failure). Equipo 1 already played error.wav.
        if resultado == "autorizado" and resultado_puerta in PUERTA_NO_ABIERTA:
            color, simbolo, titulo = COLOR["aviso"], "!", "PUERTA BLOQUEADA"
            mensaje = PUERTA_NO_ABIERTA[resultado_puerta]

        panel = tk.Frame(self.main_frame, bg=color)
        panel.pack(fill=tk.BOTH, expand=True)
        centro = tk.Frame(panel, bg=color)
        centro.place(relx=0.5, rely=0.47, anchor="center")

        tk.Label(centro, text=simbolo, font=(FUENTE, 84, "bold"), fg="white",
                 bg=color).pack()
        tk.Label(centro, text=titulo, font=(FUENTE, 28, "bold"), fg="white",
                 bg=color).pack(pady=(0, 6))
        tk.Label(centro, text=mensaje, font=(FUENTE, 16), fg="white", bg=color,
                 justify=tk.CENTER).pack()
        tk.Label(centro, text=f"{self.hardware.puerta_activa.capitalize()} · "
                              f"{datetime.now().strftime('%H:%M:%S')}",
                 font=(FUENTE, 12), fg="#f2f4f4", bg=color).pack(pady=(12, 0))

        self._cuenta_label = tk.Label(panel, text="", font=(FUENTE, 11), fg="#f2f4f4",
                                      bg=color)
        self._cuenta_label.pack(side=tk.BOTTOM, pady=10)
        self._contar(DURACION_RESULTADO_MS // 1000)

        destino = al_finalizar or self.mostrar_standby
        self.programar_accion(DURACION_RESULTADO_MS, destino)

    def _contar(self, segundos):
        self._cuenta_after = None
        try:
            self._cuenta_label.config(text=f"Regresando en {segundos} s")
        except (tk.TclError, AttributeError):
            return  # the result screen is gone
        if segundos > 1:
            self._cuenta_after = self.root.after(1000, lambda: self._contar(segundos - 1))

    # ============ screen helpers ============
    def limpiar_frame(self):
        """Clears the content of the main frame"""
        if self._pir_after is not None:
            self.root.after_cancel(self._pir_after)
            self._pir_after = None
        # Cancel the reading before destroying its widgets to avoid the
        # "invalid command name" error on a deleted canvas.
        self._cancelar("_cuenta_after")
        # Unbind Space so it does not change screens during login.
        self.root.unbind("<space>")
        self._botones_puerta = None
        self.puerta_grande_label = None

        for widget in self.main_frame.winfo_children():
            widget.destroy()

    def cancelar_facial(self):
        """Libera el intento facial cancelado y vuelve a la espera."""
        if self._cerrando or self._en_resultado:
            return

        print("[FACIAL] Reconocimiento cancelado.", flush=True)
        self.mostrar_standby()

    def fallo_facial(self, mensaje):
        """Ofrece métodos alternativos después de un fallo facial."""
        if self._cerrando:
            return

        print(f"[FACIAL] Error en el reconocedor: {mensaje}", flush=True)
        self.ventana_facial = None
        self.mostrar_alternativas_facial(
            f"No se pudo completar el reconocimiento: {mensaje}"
        )

    def usar_otro_metodo(self):
        """Deja elegir la interfaz o comenzar a ingresar datos con botones."""
        if self._cerrando:
            return

        self.ventana_facial = None
        self.mostrar_alternativas_facial(
            "Puede continuar con la pantalla o con los botones físicos."
        )

    def mostrar_alternativas_facial(self, mensaje, resultado=None):
        """Muestra opciones y conserva el intento PIR actual."""
        if self._cerrando:
            return

        self._captura_metodo = "alternativa"
        self._en_resultado = False
        self.ventana_facial = None

        # El rostro desconocido sí produce una denegación y un intento facial.
        # Los errores de cámara y el cambio de método no registran un intento.
        if resultado is not None:
            # Equipo 1 signals the rejection (red LED 2 s + error.wav).
            self.hardware.respuesta_hardware(resultado)

        self.limpiar_frame()

        frame = ttk.Frame(self.main_frame, style="Fondo.TFrame", padding=(28, 30))
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="Continúe con otro método", style="Titulo.TLabel").pack(
            pady=(10, 8))
        ttk.Label(frame, text=mensaje, style="Subtitulo.TLabel", wraplength=640,
                  justify=tk.CENTER).pack(pady=(0, 22))

        opciones = ttk.Frame(frame, style="Fondo.TFrame")
        opciones.pack()
        ttk.Button(opciones, text="Usar la pantalla", style="Primario.TButton",
                   command=self.seleccionar_interfaz_alternativa).pack(
            side=tk.LEFT, padx=6, ipadx=10)
        ttk.Button(opciones, text="Reintentar rostro", style="Secundario.TButton",
                   command=self.reintentar_reconocimiento_facial).pack(
            side=tk.LEFT, padx=6, ipadx=10)

        ttk.Label(frame, text="También puede empezar a escribir su identificador "
                              "con los botones físicos.",
                  style="Tenue.TLabel", wraplength=640, justify=tk.CENTER).pack(pady=(22, 8))

        ttk.Button(frame, text="← Pantalla de espera", style="Secundario.TButton",
                   command=self.volver_a_espera_desde_alternativa).pack(side=tk.BOTTOM,
                                                                        anchor="w")
        self._alternativas_desde = time.monotonic()

    def seleccionar_interfaz_alternativa(self):
        """Abre el login gráfico sin exigir que se active otra vez el PIR."""
        if self._captura_metodo != "alternativa":
            return

        self._captura_metodo = "interfaz_grafica"
        self.mostrar_seleccion_rol()

    def volver_a_espera_desde_alternativa(self):
        self.mostrar_standby()

    # =================================================================
    # Administration
    # =================================================================
    @staticmethod
    def _gestion():
        """scripts_db.gestion_admin (MySQL, or the simulated one with --simulado)."""
        from scripts_db import gestion_admin
        return gestion_admin

    def mostrar_menu_administrador(self, id_usuario=None, nombre=None):
        """Entrada al panel de administración (pantalla, botones o rostro).

        Es una acción local del nodo: no abre ninguna puerta (CONTEXTO §5)."""
        if id_usuario is not None:
            self.id_administrador_actual = id_usuario
        self.nombre_administrador = nombre or (self.identificador if self.identificador
                                               else "Administrador")
        self.ventana_facial = None
        self._captura_metodo = "administracion"
        self._en_resultado = False
        print(f"[ADMIN] Sesión iniciada: {self.nombre_administrador}", flush=True)
        try:
            self._gestion().registrar_evento(self.id_administrador_actual, "inicio_admin")
        except Exception as error:
            print("[ADMIN] No se registró el inicio de sesión:", error, flush=True)
        self.mostrar_menu_registro_admin(aviso=f"Bienvenido(a), {self.nombre_administrador}")

    def abrir_puerta_admin(self, puerta):
        """Opens EXTERIOR or INTERIOR for the administrator of the session.

        Same path as any opening: the central server decides for that door
        (with the method the administrator used to enter: screen, buttons or
        face) and Equipo 1 moves the servo (interlock included). The session
        ends and the result screen is shown."""
        id_usuario = self.id_administrador_actual
        if id_usuario is None:
            return
        metodo = getattr(self, "_metodo_admin", None) or "interfaz_grafica"
        nombre = self.nombre_administrador
        self.elegir_puerta(puerta)
        try:
            resultado = validar_apertura_administrador(metodo, id_usuario)
        except Exception as error:
            print("[ADMIN] No se pudo validar la apertura:", error, flush=True)
            resultado = "error_sistema"
        print(f"[ADMIN] Apertura {puerta} pedida por {nombre} ({metodo}): {resultado}",
              flush=True)
        try:
            self._gestion().registrar_evento(id_usuario, "apertura_admin",
                                             detalle=f"{puerta}: {resultado}")
        except Exception as error:
            print("[ADMIN] No se registró la apertura:", error, flush=True)
        self.cerrar_sesion_admin(motivo=f"apertura {puerta.lower()}", mostrar_espera=False)
        self.identificador = nombre or ""
        self.mostrar_resultado(resultado)

    def cerrar_sesion_admin(self, motivo="salir", mostrar_espera=True):
        if self.id_administrador_actual is not None or self.nombre_administrador:
            try:
                self._gestion().registrar_evento(self.id_administrador_actual, "fin_admin",
                                                 detalle=motivo)
            except Exception as error:
                print("[ADMIN] No se registró el fin de sesión:", error, flush=True)
        self.id_administrador_actual = None
        self.nombre_administrador = None
        self._metodo_admin = None
        self._usuarios_admin = []
        if mostrar_espera:
            self.mostrar_standby()

    def mostrar_menu_registro_admin(self, aviso=None, pestana=0):
        """Panel de administración: pestañas Usuarios y Bitácora."""
        self.limpiar_frame()
        self._en_resultado = False
        self._captura_metodo = "administracion"
        self._captura_id = ""
        self._captura_clave = ""
        self._rearmar_inactividad()

        frame = self._pantalla(padding=(16, 10))

        barra = ttk.Frame(frame, style="Fondo.TFrame")
        barra.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(barra, text="Administración", style="Titulo.TLabel").pack(side=tk.LEFT)
        if self.nombre_administrador:
            ttk.Label(barra, text=f"  ·  {self.nombre_administrador}",
                      style="Subtitulo.TLabel").pack(side=tk.LEFT, pady=(6, 0))
        ttk.Button(barra, text="Cerrar sesión", style="Secundario.TButton",
                   command=self.cerrar_sesion_admin).pack(side=tk.RIGHT)
        # The administrator can also go through: the door is chosen here.
        for puerta in ("INTERIOR", "EXTERIOR"):
            ttk.Button(barra, text=f"Abrir {puerta.lower()}", style="Exito.TButton",
                       command=lambda p=puerta: self.abrir_puerta_admin(p)
                       ).pack(side=tk.RIGHT, padx=(0, 8))

        self.admin_aviso = ttk.Label(frame, text="", style="Exito.TLabel", wraplength=740)
        self.admin_aviso.pack(fill=tk.X, side=tk.BOTTOM, pady=(4, 0))

        cuaderno = ttk.Notebook(frame)
        cuaderno.pack(fill=tk.BOTH, expand=True)
        usuarios = ttk.Frame(cuaderno, style="Fondo.TFrame", padding=(4, 8))
        bitacora = ttk.Frame(cuaderno, style="Fondo.TFrame", padding=(4, 8))
        cuaderno.add(usuarios, text="Usuarios")
        cuaderno.add(bitacora, text="Bitácora")

        self._crear_pestana_usuarios(usuarios)
        self._crear_pestana_bitacora(bitacora)
        cuaderno.select(pestana)
        cuaderno.bind("<<NotebookTabChanged>>", lambda e: (
            self.cargar_bitacora() if cuaderno.index("current") == 1 else None))

        self.cargar_usuarios()
        if pestana == 1:
            self.cargar_bitacora()
        if aviso:
            self._avisar(aviso)

    def _avisar(self, texto, error=False):
        try:
            self.admin_aviso.config(text=texto, style="Error.TLabel" if error else "Exito.TLabel")
        except (tk.TclError, AttributeError):
            pass

    # ------------------------------------------------------------ users
    def _crear_pestana_usuarios(self, parent):
        herramientas = ttk.Frame(parent, style="Fondo.TFrame")
        herramientas.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(herramientas, text="Buscar:").pack(side=tk.LEFT)
        self.buscar_usuario_var = tk.StringVar()
        buscar = ttk.Entry(herramientas, textvariable=self.buscar_usuario_var, width=22)
        buscar.pack(side=tk.LEFT, padx=(6, 10))
        self.buscar_usuario_var.trace_add("write", lambda *_: self._pintar_usuarios())
        ttk.Button(herramientas, text="+ Nuevo usuario", style="Primario.TButton",
                   command=self.mostrar_formulario_usuario_nuevo).pack(side=tk.RIGHT)

        # The action bar is packed before the table so it is never cut off.
        acciones = ttk.Frame(parent, style="Fondo.TFrame")
        acciones.pack(fill=tk.X, side=tk.BOTTOM, pady=(8, 0))

        tabla = ttk.Frame(parent, style="Fondo.TFrame")
        tabla.pack(fill=tk.BOTH, expand=True)
        columnas = ("nombre", "identificador", "rol", "estado", "rostro", "servidor")
        self.tabla_usuarios = ttk.Treeview(tabla, columns=columnas, show="headings",
                                           selectmode="browse", height=5)
        for columna, titulo, ancho, estirar in (
                ("nombre", "Nombre", 180, True), ("identificador", "Ident.", 60, False),
                ("rol", "Rol", 130, False), ("estado", "Estado", 70, False),
                ("rostro", "Rostro", 105, False), ("servidor", "Servidor central", 135, False)):
            self.tabla_usuarios.heading(columna, text=titulo)
            self.tabla_usuarios.column(columna, width=ancho, stretch=estirar,
                                       anchor="w" if estirar else "center")
        self.tabla_usuarios.tag_configure("inactivo", foreground=COLOR["neutro"])
        self.tabla_usuarios.tag_configure("sin_servidor", foreground=COLOR["aviso"])
        barra = ttk.Scrollbar(tabla, orient=tk.VERTICAL, command=self.tabla_usuarios.yview)
        self.tabla_usuarios.configure(yscrollcommand=barra.set)
        self.tabla_usuarios.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        barra.pack(side=tk.RIGHT, fill=tk.Y)
        self.tabla_usuarios.bind("<<TreeviewSelect>>", lambda e: self._actualizar_acciones())
        self.tabla_usuarios.bind("<Double-1>", lambda e: self._accion_rostro())

        self.boton_rostro = ttk.Button(acciones, text="Registrar rostro",
                                       style="Primario.TButton", command=self._accion_rostro)
        self.boton_rostro.pack(side=tk.LEFT)
        self.boton_borrar_rostro = ttk.Button(acciones, text="Borrar rostro",
                                              style="Secundario.TButton",
                                              command=self._accion_borrar_rostro)
        self.boton_borrar_rostro.pack(side=tk.LEFT, padx=(8, 0))
        self.boton_puertas = ttk.Button(acciones, text="Puertas", style="Secundario.TButton",
                                        command=self._accion_puertas)
        self.boton_puertas.pack(side=tk.LEFT, padx=8)
        self.boton_eliminar = ttk.Button(acciones, text="Eliminar usuario",
                                         style="Peligro.TButton",
                                         command=self._accion_eliminar)
        self.boton_eliminar.pack(side=tk.RIGHT)
        self._actualizar_acciones()

    def cargar_usuarios(self):
        try:
            self._usuarios_admin = list(self._gestion().listar_usuarios())
        except Exception as error:
            self._usuarios_admin = []
            self._avisar(f"No se pudieron leer los usuarios: {error}", error=True)
        # Users and doors in the central server (Equipo 3), to show both together.
        self._central_estado, self._central_error = None, None
        try:
            self._central_estado = self._central().estado_usuarios()
        except Exception as error:
            self._central_error = str(error)
            print("[SERVIDOR CENTRAL] No se leyeron los usuarios:", error, flush=True)
        self._pintar_usuarios()
        if self._central_error:
            self._avisar(f"Servidor central: {self._central_error}", error=True)

    @staticmethod
    def _central():
        """scripts_db.servidor_central_usuarios (base central_server del Equipo 3)."""
        from scripts_db import servidor_central_usuarios
        return servidor_central_usuarios

    def _texto_servidor(self, usuario):
        """Column "Servidor central": doors of the user, or why it cannot enter."""
        estado = getattr(self, "_central_estado", None)
        if estado is None:
            return "?", True
        fila = estado.get(usuario["identificador"])
        if fila is None:
            return "No registrado", True
        if not fila["activo"]:
            return "De baja", bool(usuario["activo"])
        if not fila["puertas"]:
            return "Sin puertas", bool(usuario["activo"])
        cortos = {"EXTERIOR": "Exterior", "INTERIOR": "Interior"}
        return " · ".join(cortos[p] for p in ("EXTERIOR", "INTERIOR") if p in fila["puertas"]), \
            not usuario["activo"]

    def _sincronizar_central(self, accion, identificador, puertas=None):
        """Applies a change of the panel to the central server too.

        accion: "guardar" (create / reactivate with these doors), "baja" or
        "reactivar". Returns (ok, message for the panel). A failure here never
        undoes the local change: the panel says so and "Puertas" retries."""
        try:
            central = self._central()
            if accion == "guardar":
                puertas = central.guardar_usuario(identificador, puertas)
                texto = f"En el servidor central: {central.describir_puertas(puertas)}."
            elif accion == "baja":
                if central.dar_de_baja(identificador):
                    texto = "También quedó de baja en el servidor central."
                else:
                    texto = "En el servidor central no estaba registrado o ya estaba de baja."
            elif central.reactivar(identificador):
                texto = "También se reactivó en el servidor central."
            else:
                texto = ("En el servidor central no estaba de baja: revise sus puertas "
                         "con «Puertas».")
        except Exception as error:
            print(f"[SERVIDOR CENTRAL] {accion} {identificador}: {error}", flush=True)
            return False, f"No se actualizó el servidor central: {error}"
        try:
            self._gestion().registrar_evento(
                self.id_administrador_actual, "servidor_central",
                detalle=f"{accion} {identificador}"
                        + (f": {', '.join(puertas) or 'sin puertas'}" if accion == "guardar" else ""))
        except Exception:
            pass
        return True, texto

    def _pintar_usuarios(self):
        try:
            tabla = self.tabla_usuarios
            tabla.delete(*tabla.get_children())
        except (tk.TclError, AttributeError):
            return
        filtro = self.buscar_usuario_var.get().strip().lower()
        for usuario in self._usuarios_admin:
            texto = f"{usuario['nombre']} {usuario['identificador']} {usuario['nombre_rol']}"
            if filtro and filtro not in texto.lower():
                continue
            muestras = int(usuario.get("muestras") or 0)
            servidor, desfasado = self._texto_servidor(usuario)
            etiquetas = () if usuario["activo"] else ("inactivo",)
            if desfasado and usuario["activo"]:
                etiquetas = ("sin_servidor",)
            tabla.insert("", tk.END, iid=str(usuario["id_usuario"]), values=(
                usuario["nombre"], usuario["identificador"], usuario["nombre_rol"],
                "Activo" if usuario["activo"] else "De baja",
                f"✓ {muestras} muestras" if muestras else "Sin registrar",
                servidor,
            ), tags=etiquetas)
        self._actualizar_acciones()

    def _usuario_seleccionado(self):
        try:
            seleccion = self.tabla_usuarios.selection()
        except (tk.TclError, AttributeError):
            return None
        if not seleccion:
            return None
        return next((u for u in self._usuarios_admin
                     if str(u["id_usuario"]) == seleccion[0]), None)

    def _actualizar_acciones(self):
        usuario = self._usuario_seleccionado()
        try:
            if usuario is None:
                for boton in (self.boton_rostro, self.boton_borrar_rostro, self.boton_puertas,
                              self.boton_eliminar):
                    boton.state(["disabled"])
                self.boton_rostro.config(text="Registrar rostro")
                self.boton_eliminar.config(text="Eliminar usuario", style="Peligro.TButton")
                return
            activo = bool(usuario["activo"])
            con_rostro = bool(usuario.get("muestras"))
            self.boton_rostro.config(text="Reemplazar rostro" if con_rostro
                                     else "Registrar rostro")
            self.boton_rostro.state(["!disabled"] if activo else ["disabled"])
            self.boton_puertas.state(["!disabled"] if activo else ["disabled"])
            self.boton_borrar_rostro.state(["!disabled"] if con_rostro else ["disabled"])
            if activo:
                self.boton_eliminar.config(text="Eliminar usuario", style="Peligro.TButton")
            else:
                self.boton_eliminar.config(text="Reactivar usuario", style="Exito.TButton")
            es_yo = usuario["id_usuario"] == self.id_administrador_actual
            self.boton_eliminar.state(["disabled"] if es_yo and activo else ["!disabled"])
        except (tk.TclError, AttributeError):
            pass

    def _accion_rostro(self):
        usuario = self._usuario_seleccionado()
        if usuario is None or not usuario["activo"]:
            return
        reemplazar = bool(usuario.get("muestras"))
        if reemplazar and not messagebox.askyesno(
                "Reemplazar rostro",
                f"{usuario['nombre']} ya tiene {usuario['muestras']} muestras.\n\n"
                "Se capturarán cinco nuevas; las anteriores se borran solo cuando las "
                "nuevas queden guardadas. ¿Continuar?", parent=self.root):
            return
        self.abrir_registro_rostro_admin(usuario["id_usuario"], reemplazar=reemplazar)

    def _accion_borrar_rostro(self):
        usuario = self._usuario_seleccionado()
        if usuario is None or not usuario.get("muestras"):
            return
        if not messagebox.askyesno(
                "Borrar rostro",
                f"¿Borrar las {usuario['muestras']} muestras faciales de "
                f"{usuario['nombre']}?\n\nYa no podrá entrar con el rostro hasta que se "
                "registre de nuevo.", icon="warning", parent=self.root):
            return
        try:
            borradas = self._gestion().eliminar_rostro(usuario["id_usuario"],
                                                       self.id_administrador_actual)
        except Exception as error:
            self._avisar(f"No se pudo borrar el rostro: {error}", error=True)
            return
        self.cargar_usuarios()
        self._avisar(f"Se borraron {borradas} muestras de {usuario['nombre']}.")

    def _accion_eliminar(self):
        usuario = self._usuario_seleccionado()
        if usuario is None:
            return
        try:
            gestion = self._gestion()
        except Exception as error:
            self._avisar(f"La gestión de usuarios no está disponible: {error}", error=True)
            return
        if not usuario["activo"]:
            try:
                gestion.reactivar_usuario(usuario["id_usuario"], self.id_administrador_actual)
            except Exception as error:
                self._avisar(f"No se pudo reactivar: {error}", error=True)
                return
            ok, texto = self._sincronizar_central("reactivar", usuario["identificador"])
            self.cargar_usuarios()
            self._avisar(f"{usuario['nombre']} está activo otra vez. {texto}", error=not ok)
            return

        if not messagebox.askyesno(
                "Eliminar usuario",
                f"¿Eliminar a {usuario['nombre']} ({usuario['identificador']})?\n\n"
                "Ya no podrá entrar por ningún medio. Se borran su rostro y sus "
                "sesiones de la app. Si tiene historial en la base local, la cuenta "
                "queda dada de baja para conservarlo.", icon="warning", parent=self.root):
            return
        try:
            resultado = gestion.eliminar_usuario(usuario["id_usuario"],
                                                 self.id_administrador_actual)
        except ValueError as error:
            self._avisar(str(error), error=True)
            return
        except Exception as error:
            self._avisar(f"No se pudo eliminar: {error}", error=True)
            return
        ok, texto = self._sincronizar_central("baja", usuario["identificador"])
        self.cargar_usuarios()
        if resultado == "desactivado":
            self._avisar(f"{usuario['nombre']} quedó dado de baja (tenía historial). {texto}",
                         error=not ok)
        else:
            self._avisar(f"{usuario['nombre']} fue eliminado. {texto}", error=not ok)

    # ------------------------------------------------- doors (central)
    def _accion_puertas(self):
        usuario = self._usuario_seleccionado()
        if usuario is not None and usuario["activo"]:
            self.mostrar_puertas_usuario(usuario)

    def mostrar_puertas_usuario(self, usuario):
        """Doors the central server lets this user open (door_permissions)."""
        estado = (getattr(self, "_central_estado", None) or {}).get(usuario["identificador"])
        actuales = set(estado["puertas"]) if estado and estado["activo"] else set()
        if estado is None:
            actuales = {"EXTERIOR", "INTERIOR"}   # not registered yet: suggest both

        self.limpiar_frame()
        self._rearmar_inactividad()
        frame = self._pantalla(padding=(28, 20))
        self._titulo(frame, f"Puertas de {usuario['nombre']}",
                     f"Identificador {usuario['identificador']} · permisos en el servidor "
                     "central (Equipo 3)")
        if estado is None:
            texto = "Todavía no está registrado en el servidor central: al guardar se registra."
        elif not estado["activo"]:
            texto = "Está dado de baja en el servidor central: al guardar se reactiva."
        else:
            texto = "Marque las puertas por las que puede entrar."
        ttk.Label(frame, text=texto, style="Subtitulo.TLabel").pack(pady=(0, 14))

        tarjeta = ttk.Frame(frame, style="Tarjeta.TFrame", padding=(30, 16))
        tarjeta.pack()
        variables = {}
        for puerta in ("EXTERIOR", "INTERIOR"):
            variables[puerta] = tk.BooleanVar(value=puerta in actuales)
            ttk.Checkbutton(tarjeta, text=f"Puerta {puerta.lower()}",
                            variable=variables[puerta], style="Tarjeta.TCheckbutton").pack(anchor="w", pady=6)

        def guardar():
            puertas = [p for p, v in variables.items() if v.get()]
            ok, texto = self._sincronizar_central("guardar", usuario["identificador"], puertas)
            self.mostrar_menu_registro_admin()
            self._avisar(f"{usuario['nombre']}: {texto}", error=not ok)

        botones = ttk.Frame(frame, style="Fondo.TFrame")
        botones.pack(side=tk.BOTTOM, pady=(10, 0))
        ttk.Button(botones, text="Guardar", style="Exito.TButton",
                   command=guardar).pack(side=tk.LEFT, padx=6)
        ttk.Button(botones, text="Cancelar", style="Secundario.TButton",
                   command=self.mostrar_menu_registro_admin).pack(side=tk.LEFT, padx=6)

    # --------------------------------------------------------- new user
    def mostrar_formulario_usuario_nuevo(self):
        """Muestra el formulario para crear una cuenta."""
        try:
            roles = list(self._gestion().listar_roles())
        except Exception as error:
            self._avisar(f"No se pudieron cargar los roles: {error}", error=True)
            return
        if not roles:
            self._avisar("No hay roles disponibles para asignar.", error=True)
            return

        self.limpiar_frame()
        self._rearmar_inactividad()
        frame = self._pantalla(padding=(28, 12))
        self._titulo(frame, "Nuevo usuario",
                     f"Identificador de {LARGO_ID} dígitos y clave de {LARGO_CLAVE}, "
                     f"solo con {DIGITOS[0]}–{DIGITOS[-1]} para que funcionen "
                     "en los botones", pady=(0, 10))

        # Buttons and error first, at the bottom, so they always fit on 480 px.
        botones = ttk.Frame(frame, style="Fondo.TFrame")
        botones.pack(side=tk.BOTTOM, pady=(6, 0))
        error_label = ttk.Label(frame, text="", style="Error.TLabel")
        error_label.pack(side=tk.BOTTOM, pady=(4, 0))

        tarjeta = ttk.Frame(frame, style="Tarjeta.TFrame", padding=(22, 10))
        tarjeta.pack()
        campos = {}

        def campo(fila, etiqueta, ayuda=None, **opciones):
            ttk.Label(tarjeta, text=etiqueta, style="Tarjeta.TLabel",
                      font=(FUENTE, 12, "bold")).grid(row=fila, column=0, sticky="e",
                                                      padx=(0, 10), pady=3)
            entrada = ttk.Entry(tarjeta, width=26, font=(FUENTE, 13), **opciones)
            entrada.grid(row=fila, column=1, sticky="w", pady=3)
            if ayuda:
                ttk.Label(tarjeta, text=ayuda, style="TarjetaTenue.TLabel").grid(
                    row=fila, column=2, sticky="w", padx=(8, 0))
            return entrada

        campos["nombre"] = campo(0, "Nombre")
        campos["identificador"] = campo(1, "Identificador", f"{LARGO_ID} dígitos")
        campos["clave"] = campo(2, "Clave", f"{LARGO_CLAVE} dígitos", show="•")
        campos["confirmacion"] = campo(3, "Repita la clave", show="•")

        ttk.Label(tarjeta, text="Rol", style="Tarjeta.TLabel",
                  font=(FUENTE, 12, "bold")).grid(row=4, column=0, sticky="e",
                                                  padx=(0, 10), pady=5)
        selector_rol = ttk.Combobox(tarjeta, values=[r["nombre_rol"] for r in roles],
                                    state="readonly", width=24, font=(FUENTE, 13))
        selector_rol.grid(row=4, column=1, sticky="w", pady=5)
        general = next((i for i, r in enumerate(roles)
                        if "general" in r["nombre_rol"].lower()), 0)
        selector_rol.current(general)

        ttk.Label(tarjeta, text="Puertas", style="Tarjeta.TLabel",
                  font=(FUENTE, 12, "bold")).grid(row=5, column=0, sticky="e",
                                                  padx=(0, 10), pady=3)
        fila_puertas = ttk.Frame(tarjeta, style="Tarjeta.TFrame")
        fila_puertas.grid(row=5, column=1, columnspan=2, sticky="w", pady=3)
        puertas_vars = {p: tk.BooleanVar(value=True) for p in ("EXTERIOR", "INTERIOR")}
        for puerta, variable in puertas_vars.items():
            ttk.Checkbutton(fila_puertas, text=puerta.capitalize(),
                            variable=variable, style="Tarjeta.TCheckbutton").pack(side=tk.LEFT, padx=(0, 14))

        registrar_rostro_ahora = tk.BooleanVar(value=True)
        ttk.Checkbutton(tarjeta, text="Registrar el rostro al terminar",
                        variable=registrar_rostro_ahora, style="Tarjeta.TCheckbutton").grid(row=6, column=1, sticky="w",
                                                              pady=(4, 0))

        def guardar_usuario():
            if campos["clave"].get() != campos["confirmacion"].get():
                error_label.config(text="Las claves no coinciden.")
                campos["confirmacion"].focus_set()
                return
            try:
                id_usuario = self._gestion().crear_usuario(
                    nombre=campos["nombre"].get(),
                    identificador=campos["identificador"].get(),
                    clave=campos["clave"].get(),
                    id_rol=roles[selector_rol.current()]["id_rol"],
                    id_actor=self.id_administrador_actual,
                    digitos=DIGITOS,
                )
            except ValueError as error:
                error_label.config(text=str(error))
                return
            except Exception as error:
                error_label.config(text=f"No se pudo crear el usuario: {error}")
                return

            nombre = campos["nombre"].get().strip()
            identificador = campos["identificador"].get().strip()
            # Also in the central server, which is the one that decides the doors.
            ok, texto = self._sincronizar_central(
                "guardar", identificador, [p for p, v in puertas_vars.items() if v.get()])
            if not ok:
                messagebox.showwarning(
                    "Servidor central",
                    f"{nombre} se creó en el nodo, pero no en el servidor central, así que "
                    f"todavía no podrá entrar.\n\n{texto}\n\nUse «Puertas» en la lista "
                    "para reintentar.", parent=self.root)
            if registrar_rostro_ahora.get():
                self.abrir_registro_rostro_admin(id_usuario)
                return
            self.mostrar_menu_registro_admin(
                aviso=f"Se creó a {nombre}. {texto if ok else 'Falta el servidor central.'}")

        ttk.Button(botones, text="Crear usuario", style="Exito.TButton",
                   command=guardar_usuario).pack(side=tk.LEFT, padx=6)
        ttk.Button(botones, text="Cancelar", style="Secundario.TButton",
                   command=self.mostrar_menu_registro_admin).pack(side=tk.LEFT, padx=6)
        campos["nombre"].focus_set()

    # ------------------------------------------------------ face capture
    def mostrar_usuarios_para_registro_admin(self):
        """Compatibilidad: la lista de usuarios ahora está en el panel."""
        self.mostrar_menu_registro_admin()

    def abrir_registro_rostro_admin(self, id_usuario, reemplazar=False):
        """Abre la captura guiada para un usuario existente o recién creado."""
        try:
            from reconocimiento_facial.registrar_rostro import abrir_registro_rostro

            self.ventana_registro_rostro = abrir_registro_rostro(
                parent=self.root,
                id_usuario=id_usuario,
                al_completar=self.registro_finalizado,
                reemplazar=reemplazar,
            )
        except Exception as error:
            self.ventana_registro_rostro = None
            # La cuenta ya creada se conserva, aunque no se abra la cámara.
            self.mostrar_menu_registro_admin()
            self._avisar(f"No se pudo iniciar el registro facial: {error}", error=True)

    def registro_finalizado(self, id_usuario=None):
        """Vuelve al panel de administración al cerrar la captura facial."""
        ventana = self.ventana_registro_rostro
        self.ventana_registro_rostro = None
        # RegistroRostro deja en ids_insertados las muestras que guardó.
        guardado = bool(getattr(ventana, "ids_insertados", None))
        if self._cerrando or self._captura_metodo != "administracion":
            return
        try:
            self.root.after_idle(lambda: self._despues_del_registro(id_usuario, guardado))
        except tk.TclError:
            pass

    def _despues_del_registro(self, id_usuario, guardado):
        self.mostrar_menu_registro_admin()
        usuario = next((u for u in self._usuarios_admin if u["id_usuario"] == id_usuario), None)
        if usuario is None:
            return
        muestras = int(usuario.get("muestras") or 0)
        if guardado:
            try:
                self._gestion().registrar_evento(self.id_administrador_actual,
                                                 "registro_rostro", id_usuario,
                                                 f"{muestras} muestras")
            except Exception:
                pass
            self._avisar(f"Rostro de {usuario['nombre']} registrado ({muestras} muestras).")
        elif not muestras:
            self._avisar(f"{usuario['nombre']} sigue sin rostro registrado.", error=True)
        else:
            self._avisar(f"Registro cancelado: {usuario['nombre']} conserva su rostro anterior.")
        try:
            self.tabla_usuarios.selection_set(str(id_usuario))
            self.tabla_usuarios.see(str(id_usuario))
        except (tk.TclError, AttributeError):
            pass

    # ------------------------------------------------------------- log
    def _crear_pestana_bitacora(self, parent):
        filtros = ttk.Frame(parent, style="Fondo.TFrame")
        filtros.pack(fill=tk.X, pady=(0, 6))

        def selector(etiqueta, opciones, inicial, ancho):
            ttk.Label(filtros, text=etiqueta).pack(side=tk.LEFT, padx=(0, 4))
            combo = ttk.Combobox(filtros, values=[o[0] for o in opciones], state="readonly",
                                 width=ancho)
            combo.current(inicial)
            combo.pack(side=tk.LEFT, padx=(0, 10))
            combo.bind("<<ComboboxSelected>>", lambda e: self.cargar_bitacora())
            return combo

        resultados = [("Todos", None)] + [(v, k) for k, v in RESULTADOS.items()]
        self._filtro_tipo = selector("Tipo", TIPOS_BITACORA, 0, 13)
        self._filtro_resultado = selector("Resultado", resultados, 0, 16)
        self._filtro_periodo = selector("Periodo", PERIODOS, 1, 13)
        self._opciones_resultado = resultados

        busqueda = ttk.Frame(parent, style="Fondo.TFrame")
        busqueda.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(busqueda, text="Buscar:").pack(side=tk.LEFT)
        self.buscar_bitacora_var = tk.StringVar()
        entrada = ttk.Entry(busqueda, textvariable=self.buscar_bitacora_var, width=24)
        entrada.pack(side=tk.LEFT, padx=(6, 10))
        entrada.bind("<Return>", lambda e: self.cargar_bitacora())
        ttk.Button(busqueda, text="Actualizar", style="Secundario.TButton",
                   command=self.cargar_bitacora).pack(side=tk.LEFT)
        self.resumen_bitacora = ttk.Label(busqueda, text="", style="Tenue.TLabel")
        self.resumen_bitacora.pack(side=tk.RIGHT)

        tabla = ttk.Frame(parent, style="Fondo.TFrame")
        tabla.pack(fill=tk.BOTH, expand=True)
        columnas = ("fecha", "puerta", "usuario", "metodo", "resultado", "detalle")
        self.tabla_bitacora = ttk.Treeview(tabla, columns=columnas, show="headings",
                                           selectmode="browse", height=5)
        for columna, titulo, ancho, estirar in (
                ("fecha", "Fecha y hora", 118, False), ("puerta", "Puerta", 68, False),
                ("usuario", "Usuario", 160, True), ("metodo", "Método / acción", 118, False),
                ("resultado", "Resultado", 140, False), ("detalle", "Detalle", 110, True)):
            self.tabla_bitacora.heading(columna, text=titulo)
            self.tabla_bitacora.column(columna, width=ancho, stretch=estirar, anchor="w")
        self.tabla_bitacora.tag_configure("ok", foreground=COLOR["exito"])
        self.tabla_bitacora.tag_configure("denegado", foreground=COLOR["peligro"])
        self.tabla_bitacora.tag_configure("falla", foreground=COLOR["aviso"])
        self.tabla_bitacora.tag_configure("admin", foreground=COLOR["primario"])
        barra = ttk.Scrollbar(tabla, orient=tk.VERTICAL, command=self.tabla_bitacora.yview)
        self.tabla_bitacora.configure(yscrollcommand=barra.set)
        self.tabla_bitacora.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        barra.pack(side=tk.RIGHT, fill=tk.Y)

    def cargar_bitacora(self):
        try:
            tabla = self.tabla_bitacora
            tipo = TIPOS_BITACORA[self._filtro_tipo.current()][1]
            resultado = self._opciones_resultado[self._filtro_resultado.current()][1]
            dias = PERIODOS[self._filtro_periodo.current()][1]
            texto = self.buscar_bitacora_var.get().strip().lower()
        except (tk.TclError, AttributeError):
            return

        try:
            from nodo import historial, servicio
            filas = historial.leer(limite=1000, tipo=tipo, dias=dias, resultado=resultado)
            pendientes = sum(n.almacen.pendientes() for n in servicio.todos())
        except Exception as error:
            self._avisar(f"No se pudo leer la bitácora: {error}", error=True)
            return

        # Names of the users, to show "Nombre (1111)" instead of only the identifier.
        nombres = {u["identificador"]: u["nombre"] for u in self._usuarios_admin}

        tabla.delete(*tabla.get_children())
        conteo = {"ok": 0, "denegado": 0, "falla": 0}
        mostradas = 0
        for fila in filas:
            if fila["tipo"] == "admin":
                usuario = fila["identificador"] or "—"
                metodo = ACCIONES_ADMIN.get(fila["metodo"], fila["metodo"] or "")
                resultado_txt = ""
                etiqueta = "admin"
            else:
                ident = fila["identificador"]
                usuario = (f"{nombres[ident]} ({ident})" if ident in nombres
                           else ident or "No identificado")
                metodo = METODOS.get(fila["metodo"], fila["metodo"] or "—")
                resultado_txt = RESULTADOS.get(fila["resultado"], fila["resultado"] or "")
                etiqueta = _resultado_etiqueta(fila["resultado"])
            detalle = fila["detalle"] or ""
            if fila["tipo"] == "acceso" and fila["en_linea"] == 0:
                detalle = detalle or "sin conexión"
            valores = (datetime.fromtimestamp(fila["momento"]).strftime("%d/%m %H:%M:%S"),
                       (fila["puerta"] or "").capitalize(), usuario, metodo,
                       resultado_txt, detalle)
            if texto and texto not in " ".join(map(str, valores)).lower():
                continue
            if fila["tipo"] == "acceso" and etiqueta in conteo:
                conteo[etiqueta] += 1
            tabla.insert("", tk.END, values=valores, tags=(etiqueta,) if etiqueta else ())
            mostradas += 1

        resumen = (f"{mostradas} registros · {conteo['ok']} autorizados · "
                   f"{conteo['denegado']} denegados · {conteo['falla']} fallas")
        if pendientes:
            resumen += f" · {pendientes} por sincronizar"
        self.resumen_bitacora.config(text=resumen)
