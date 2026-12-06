"""Access logic module: decides whether an access attempt is authorized.

v2 (nodo de acceso, Equipo 2). Same public functions and the same four results
as the prototype, so access_flow.py, gui.py, headless_mode.py and the mobile
API did not change:

    "autorizado", "sin_permiso", "no_reconocido", "error_sistema"

What changed is WHERE the decision is made:

    1. Identity is still verified on the node, with the local database of the
       prototype (scripts_db.db_conexion): password, face embedding or mobile
       session. This produces the user's identifier ("1111"...) or None.
    2. The decision for THIS door is made by the central server (Equipo 3)
       through nodo.servicio, which also logs the attempt centrally.
    3. Without a server, nodo.servicio decides with its cache / the local role
       permission (see [sin_conexion] in the TOML) and queues the event.

The administration menu (local configuration of this node) stays local and
keeps logging in the local database, as before.

Public interface (unchanged):
    normalizar_rol(nombre) -> str
    validar_acceso_por_rol(identificador, clave, rol_seleccionado) -> str
    validar_acceso_por_botones(identificador, clave) -> str
    validar_acceso_por_rostro(id_usuario) -> str
    validar_acceso_movil(id_usuario) -> str
    buscar_administrador_por_credenciales(identificador, clave)
    obtener_administrador_activo(id_usuario)
    registrar_autenticacion_administrador(id_usuario, mecanismo)
"""
import unicodedata

from nodo import servicio as _servicio

try:
    from scripts_db.db_conexion import buscar_usuario, registrar_intento
except ImportError:
    print("Error: No se pudo importar db_conexion. No se autorizarán accesos.")
    buscar_usuario = registrar_intento = None

try:
    from scripts_db.db_conexion import obtener_permisos_por_usuario
except ImportError:
    obtener_permisos_por_usuario = None

try:
    from scripts_db.db_conexion import obtener_identificador
except ImportError:
    obtener_identificador = None


def _nodo():
    return _servicio.obtener()


def _permiso_local(usuario):
    """permiso_apertura del rol local; solo se usa sin conexión."""
    if not usuario:
        return None
    return bool(usuario.get("activo")) and bool(usuario.get("permiso_apertura"))


def _decidir(metodo, identificador, permiso_rol_local=None):
    try:
        return _nodo().decidir(metodo, identificador, permiso_rol_local)
    except Exception as error:
        print(f"Error al decidir acceso ({metodo}):", error, flush=True)
        return "error_sistema"


# ============================================================ administración
def buscar_administrador_por_credenciales(identificador, clave):
    """Devuelve el usuario si está activo y tiene permiso de administración."""
    if buscar_usuario is None:
        return None

    try:
        usuario = buscar_usuario(identificador, clave)
        if (
            usuario
            and usuario.get("activo")
            and usuario.get("permiso_administracion")
        ):
            return usuario
    except Exception as error:
        print("Error al comprobar administrador:", error, flush=True)

    return None


def obtener_administrador_activo(id_usuario):
    """Devuelve los datos si el usuario activo tiene permiso de administración."""
    if obtener_permisos_por_usuario is None:
        return None

    try:
        usuario = obtener_permisos_por_usuario(id_usuario)
        if (
            usuario
            and usuario.get("activo")
            and usuario.get("permiso_administracion")
        ):
            return usuario
    except Exception as error:
        print("Error al comprobar permisos administrativos:", error, flush=True)

    return None


def registrar_autenticacion_administrador(id_usuario, mecanismo):
    """Registra el acceso al menú administrativo usando el método de autenticación."""
    if registrar_intento is None:
        return False

    try:
        registrar_intento(id_usuario, mecanismo, "autorizado")
        return True
    except Exception as error:
        print("Error al registrar autenticación administrativa:", error, flush=True)
        return False


# ==================================================================== acceso
def normalizar_rol(nombre):
    # Allows comparing "Servicio técnico" and "servicio_tecnico" without
    # differences in accents, case or separators.
    texto = unicodedata.normalize("NFKD", str(nombre or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().replace("_", " ").split())


def validar_acceso_por_rol(identificador, clave, rol_seleccionado):
    """Screen path. The role chosen on screen is checked locally (the central
    server does not know the prototype roles); the door decision is central."""
    if buscar_usuario is None:
        return "error_sistema"
    try:
        usuario = buscar_usuario(identificador, clave)
    except Exception as error:
        print("Error al validar usuario y rol:", error, flush=True)
        return "error_sistema"

    if usuario is None:
        return _decidir("interfaz_grafica", None)

    rol_real = normalizar_rol(usuario["nombre_rol"])
    rol_pedido = {"general": "usuario general", "technical": "servicio tecnico",
                  "admin": "administrador"}.get(rol_seleccionado)
    es_admin = bool(usuario.get("permiso_administracion"))

    if rol_pedido == "administrador":
        # Entering the menu is a local action of this node, not a door opening.
        resultado = "autorizado" if es_admin and usuario.get("activo") else "sin_permiso"
        if registrar_intento is not None:
            try:
                registrar_intento(usuario["id_usuario"], "interfaz_grafica", resultado)
            except Exception as error:
                print("Error al registrar intento local:", error, flush=True)
        return resultado

    if rol_pedido is None or not (es_admin or rol_real == rol_pedido):
        # Wrong role for this user: rejected without asking the server, but it
        # is still recorded centrally as "no permission".
        _nodo().registrar_decision_local("interfaz_grafica", identificador, "sin_permiso")
        return "sin_permiso"

    return _decidir("interfaz_grafica", identificador, _permiso_local(usuario))


def validar_acceso_por_botones(identificador, clave):
    """Button path: local password check, central decision for this door."""
    if buscar_usuario is None:
        return "error_sistema"
    try:
        usuario = buscar_usuario(identificador, clave)
    except Exception as error:
        print("Error al validar botones:", error, flush=True)
        return "error_sistema"
    if usuario is None:
        return _decidir("botones", None)
    return _decidir("botones", identificador, _permiso_local(usuario))


def _decidir_por_id(metodo, id_usuario):
    if id_usuario is None:
        return _decidir(metodo, None)
    if obtener_identificador is None:
        return "error_sistema"
    try:
        usuario = obtener_identificador(id_usuario)
    except Exception as error:
        print(f"Error al consultar el usuario {id_usuario}:", error, flush=True)
        return "error_sistema"
    if usuario is None:
        return _decidir(metodo, None)
    return _decidir(metodo, usuario["identificador"], _permiso_local(usuario))


def validar_acceso_por_rostro(id_usuario):
    """Facial path: id_usuario comes from the local face comparison
    (None = unknown face)."""
    return _decidir_por_id("facial", id_usuario)


def validar_acceso_movil(id_usuario):
    """Mobile path: id_usuario comes from the local mobile session."""
    return _decidir_por_id("app_movil", id_usuario)
