"""Base local SIMULADA (sustituye a scripts_db.db_conexion y a
scripts_db.gestion_admin) para probar en una laptop sin MySQL. Tiene los mismos
usuarios de prueba que db_squema.sql del prototipo. Solo se usa con --simulado
cuando mysql-connector no está instalado, o con --base-simulada; en la
Raspberry se usa la base MySQL real.

Los cambios del menú de administración (altas, bajas, borrados) viven en
memoria mientras corre el programa.
"""
import itertools
import sys
import types
from datetime import datetime

ROLES = [
    # id_rol, nombre_rol, permiso_apertura, permiso_administracion
    (1, "Usuario general", 1, 0),
    (2, "Administrador", 1, 1),
    (3, "Servicio técnico", 1, 0),
    (4, "Sin permisos", 0, 0),
]

# Cada usuario es un dict para que el menú de administración pueda cambiarlo.
USUARIOS = [
    {"id_usuario": 1, "nombre": "Usuario General Prueba", "identificador": "1111",
     "clave": "123123", "id_rol": 1, "activo": 1},
    {"id_usuario": 2, "nombre": "Administrador Prueba", "identificador": "1112",
     "clave": "112233", "id_rol": 2, "activo": 1},
    {"id_usuario": 3, "nombre": "Servicio Técnico Prueba", "identificador": "1113",
     "clave": "332211", "id_rol": 3, "activo": 1},
    {"id_usuario": 4, "nombre": "Usuario Sin Permisos", "identificador": "1121",
     "clave": "321321", "id_rol": 4, "activo": 1},
]
INTENTOS = []
_ids_usuario = itertools.count(5)
_ids_intento = itertools.count(1)


def _rol(id_rol):
    return next(r for r in ROLES if r[0] == id_rol)


def _fila(u):
    rol = _rol(u["id_rol"])
    return {"id_usuario": u["id_usuario"], "nombre": u["nombre"],
            "identificador": u["identificador"], "nombre_rol": rol[1],
            "activo": u["activo"], "permiso_apertura": rol[2],
            "permiso_administracion": rol[3]}


def _por_id(id_usuario):
    return next((u for u in USUARIOS if u["id_usuario"] == int(id_usuario)), None)


# ------------------------------------------------- scripts_db.db_conexion
def buscar_usuario(identificador, clave):
    return next((_fila(u) for u in USUARIOS
                 if u["identificador"] == identificador and u["clave"] == clave), None)


def obtener_permisos_por_usuario(id_usuario):
    u = _por_id(id_usuario)
    return _fila(u) if u else None


obtener_identificador = obtener_permisos_por_usuario


def registrar_intento(id_usuario, mecanismo, resultado):
    INTENTOS.append({"id_intento": next(_ids_intento), "id_usuario": id_usuario,
                     "fecha_hora": datetime.now(), "mecanismo": mecanismo,
                     "resultado": resultado})
    print(f"[BASE LOCAL SIMULADA] intento local: {id_usuario} {mecanismo} {resultado}", flush=True)


def listar_usuarios_activos():
    return [{"id_usuario": u["id_usuario"], "nombre": u["nombre"],
             "identificador": u["identificador"]} for u in USUARIOS if u["activo"]]


def listar_roles():
    return [{"id_rol": r[0], "nombre_rol": r[1]} for r in ROLES]


def cargar_embeddings_activos():
    return []


# ------------------------------------------------ scripts_db.gestion_admin
def _registrar_evento(id_actor, accion, id_afectado=None, detalle=None):
    from nodo import historial

    def describir(id_usuario):
        u = _por_id(id_usuario) if id_usuario is not None else None
        return f"{u['nombre']} ({u['identificador']})" if u else (
            None if id_usuario is None else f"usuario {id_usuario}")
    return historial.registrar_admin(
        accion, actor=describir(id_actor),
        afectado=describir(id_afectado) if id_afectado != id_actor else None,
        detalle=detalle)


def _listar_usuarios():
    filas = []
    for u in USUARIOS:
        fila = _fila(u)
        fila["muestras"] = 0
        filas.append(fila)
    return sorted(filas, key=lambda f: (not f["activo"], f["nombre"]))


def _crear_usuario(nombre, identificador, clave, id_rol, id_actor=None, digitos="1234"):
    from scripts_db.gestion_admin_reglas import validar_formato
    nombre = str(nombre or "").strip()
    identificador = str(identificador or "").strip()
    clave = str(clave or "")
    if not nombre:
        raise ValueError("Escriba el nombre.")
    validar_formato(identificador, clave, digitos)
    if any(u["identificador"] == identificador for u in USUARIOS):
        raise ValueError("Ese identificador ya está registrado.")
    if not any(r[0] == int(id_rol) for r in ROLES):
        raise ValueError("El rol seleccionado no existe.")
    nuevo = {"id_usuario": next(_ids_usuario), "nombre": nombre,
             "identificador": identificador, "clave": clave,
             "id_rol": int(id_rol), "activo": 1}
    USUARIOS.append(nuevo)
    _registrar_evento(id_actor, "alta_usuario", nuevo["id_usuario"],
                      f"{nombre} ({identificador})")
    return nuevo["id_usuario"]


def _es_admin_activo(u):
    return u["activo"] and _rol(u["id_rol"])[3]


def _eliminar_usuario(id_usuario, id_actor):
    u = _por_id(id_usuario)
    if id_actor is not None and int(id_actor) == int(id_usuario):
        raise ValueError("No puede eliminar su propia cuenta.")
    if u is None:
        raise ValueError("El usuario ya no existe.")
    if _es_admin_activo(u) and not any(
            _es_admin_activo(o) for o in USUARIOS if o is not u):
        raise ValueError("Es el último administrador activo: no se puede eliminar.")
    detalle = f"{u['nombre']} ({u['identificador']})"
    if any(i["id_usuario"] == u["id_usuario"] for i in INTENTOS):
        u["activo"] = 0
        _registrar_evento(id_actor, "baja_usuario", u["id_usuario"], detalle)
        return "desactivado"
    USUARIOS.remove(u)
    _registrar_evento(id_actor, "borrado_usuario", u["id_usuario"], detalle)
    return "eliminado"


def _reactivar_usuario(id_usuario, id_actor):
    u = _por_id(id_usuario)
    if u is None or u["activo"]:
        raise ValueError("El usuario ya no existe o ya estaba activo.")
    u["activo"] = 1
    _registrar_evento(id_actor, "reactivacion", u["id_usuario"])


def _eliminar_rostro(id_usuario, id_actor):
    _registrar_evento(id_actor, "borrado_rostro", id_usuario, "0 muestra(s)")
    return 0


def _modulo(nombre, funciones):
    modulo = types.ModuleType(nombre)
    for clave, valor in funciones.items():
        setattr(modulo, clave, valor)
    return modulo


# Simulated central server base (central_server of Equipo 3): identifier ->
# {"activo", "puertas"}. Same behavior as scripts_db.servidor_central_usuarios.
CENTRAL = {ident: {"activo": True, "puertas": ["EXTERIOR", "INTERIOR"]}
           for ident in ("1111", "1112", "1113", "1121")}


def _central_guardar(identificador, puertas):
    puertas = list(dict.fromkeys(puertas or ()))
    if any(p not in ("EXTERIOR", "INTERIOR") for p in puertas):
        raise ValueError("Las puertas solo pueden ser EXTERIOR o INTERIOR.")
    CENTRAL[str(identificador)] = {"activo": True, "puertas": sorted(puertas)}
    return sorted(puertas)


def _central_activo(identificador, activo):
    fila = CENTRAL.get(str(identificador))
    if fila is None or fila["activo"] == activo:
        return False
    fila["activo"] = activo
    return True


def instalar():
    import scripts_db
    conexion = _modulo("scripts_db.db_conexion", {
        nombre: globals()[nombre] for nombre in (
            "buscar_usuario", "obtener_permisos_por_usuario", "obtener_identificador",
            "registrar_intento", "listar_usuarios_activos", "listar_roles",
            "cargar_embeddings_activos")})
    sys.modules["scripts_db.db_conexion"] = conexion
    scripts_db.db_conexion = conexion

    from scripts_db import gestion_admin_reglas as reglas
    gestion = _modulo("scripts_db.gestion_admin", {
        "listar_usuarios": _listar_usuarios,
        "listar_roles": listar_roles,
        "crear_usuario": _crear_usuario,
        "eliminar_usuario": _eliminar_usuario,
        "reactivar_usuario": _reactivar_usuario,
        "eliminar_rostro": _eliminar_rostro,
        "registrar_evento": _registrar_evento,
        "validar_formato": reglas.validar_formato,
    })
    for nombre in dir(reglas):
        if nombre.isupper():
            setattr(gestion, nombre, getattr(reglas, nombre))
    sys.modules["scripts_db.gestion_admin"] = gestion
    scripts_db.gestion_admin = gestion

    from scripts_db import servidor_central_usuarios as central_real
    central = _modulo("scripts_db.servidor_central_usuarios", {
        "estado_usuarios": lambda: {k: {"activo": v["activo"], "puertas": list(v["puertas"])}
                                    for k, v in CENTRAL.items()},
        "guardar_usuario": _central_guardar,
        "dar_de_baja": lambda identificador: _central_activo(identificador, False),
        "reactivar": lambda identificador: _central_activo(identificador, True),
        "configurado": lambda: True,
        "describir_puertas": central_real.describir_puertas,
        "PUERTAS": central_real.PUERTAS,
    })
    sys.modules["scripts_db.servidor_central_usuarios"] = central
    scripts_db.servidor_central_usuarios = central
    print("[SIMULADO] Base local simulada (usuarios de prueba 1111, 1112, 1113, 1121).",
          flush=True)
