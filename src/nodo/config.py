"""Configuración del nodo, leída de archivos TOML.

Hay UNA sola Raspberry para las dos puertas. El programa se arranca con
config/raspberry-unica.toml, que apunta a los dos archivos de nodo lógico
(config/nodo-exterior.toml y config/nodo-interior.toml): cada puerta conserva
su token, su política sin conexión y su bandeja de eventos. La ruta se indica
con --config o con la variable de entorno NODO_CONFIG; sin ninguna de las dos
se usa config/raspberry-unica.toml.

La parte física (pines, ángulos, tiempos de cierre, alarma) es del Equipo 1 y
está en equipo1/config.py. Los [pines] de los TOML deben coincidir con ella;
si no, el programa no arranca (ver validar_sistema).
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

PUERTAS_VALIDAS = ("EXTERIOR", "INTERIOR")
POLITICAS_SIN_CONEXION = ("cache", "denegar")
APIS_SERVIDOR = ("contrato", "guia")


@dataclass
class SeccionNodo:
    id: str = "nodo-exterior"
    # Código de puerta del Equipo 3: EXTERIOR o INTERIOR.
    puerta: str = "EXTERIOR"
    # Carpeta donde se guardan la bandeja de eventos y la caché (SQLite).
    carpeta_datos: str = "datos"


@dataclass
class SeccionServidor:
    # Qué API del Equipo 3 se usa:
    #   "contrato": /api/v1/access-requests, /events/sync, /health
    #               (respuesta del Equipo 3 al contrato, 4 dic: HTTPS 8443 + token)
    #   "guia":     POST /access/node (Guía de Integración del Equipo 3 y api.py:
    #               HTTP 8000, sin sincronización ni autenticación). Los eventos
    #               sin conexión se quedan en la bandeja hasta que exista la ruta.
    api: str = "contrato"
    url: str = "http://127.0.0.1:8080"
    # CA para verificar el certificado del servidor (vacío = CA del sistema).
    ca: str = ""
    # Certificado y clave del nodo para TLS mutuo (opcionales).
    certificado_cliente: str = ""
    clave_cliente: str = ""
    # Token del nodo; se envía como "Authorization: Bearer ...".
    token: str = ""
    # Si el servidor no responde en este tiempo se decide sin conexión.
    tiempo_espera_s: float = 2.0
    intervalo_latido_s: float = 10.0


@dataclass
class SeccionSinConexion:
    # "cache": usa la última decisión del servidor guardada para ese
    #          usuario y puerta; si no hay, el permiso del rol local.
    # "denegar": sin servidor no se abre (recomendado para la puerta interior).
    politica: str = "cache"
    # Antigüedad máxima de una decisión guardada para usarla sin conexión.
    vigencia_cache_horas: float = 24.0
    # Si no hay decisión guardada, usar el permiso_apertura del rol local.
    usar_permiso_rol_local: bool = True


@dataclass
class SeccionSincronizacion:
    lote_maximo: int = 50          # el Equipo 3 acepta de 1 a 100
    intervalo_s: float = 5.0
    reintento_maximo_s: float = 60.0
    # Además de la decisión, reportar lo que pasó físicamente con la puerta
    # (abierta, bloqueada por interbloqueo, falla de apertura).
    reportar_resultado_puerta: bool = True


@dataclass
class SeccionComandos:
    # Canal servidor -> nodo para solicitudes de la app autorizadas por el
    # servidor (BPMN del Equipo 3). Desactivado hasta que el backend lo tenga.
    habilitado: bool = False
    espera_larga_s: float = 20.0


@dataclass
class SeccionPines:
    """Numeración BCM. Deben ser los de equipo1/config.py (tabla del Equipo 1);
    se comprueba al arrancar. Los compartidos se toman del PRIMER nodo y cada
    nodo indica el servo de su puerta."""
    pir: int = 27
    boton_1: int = 14
    boton_2: int = 15
    boton_3: int = 18
    boton_4: int = 22
    led_verde: int = 23
    led_rojo: int = 24
    buzzer: int = 25
    servo: int = 26


@dataclass
class SeccionApiLocal:
    # API HTTPS del nodo que ya usa la app móvil (/presence, /access-requests
    # y /estado-puerta, que informa si la puerta seleccionada está cerrada).
    host: str = ""
    puerto: int = 8000
    certificado: str = ""
    clave_privada: str = ""


@dataclass
class ConfigNodo:
    nodo: SeccionNodo = field(default_factory=SeccionNodo)
    servidor: SeccionServidor = field(default_factory=SeccionServidor)
    sin_conexion: SeccionSinConexion = field(default_factory=SeccionSinConexion)
    sincronizacion: SeccionSincronizacion = field(default_factory=SeccionSincronizacion)
    comandos: SeccionComandos = field(default_factory=SeccionComandos)
    pines: SeccionPines = field(default_factory=SeccionPines)
    api_local: SeccionApiLocal = field(default_factory=SeccionApiLocal)
    ruta: str = ""

    @property
    def carpeta_datos(self) -> Path:
        carpeta = Path(self.nodo.carpeta_datos)
        if not carpeta.is_absolute() and self.ruta:
            carpeta = Path(self.ruta).resolve().parent.parent / carpeta
        return carpeta


class ErrorConfiguracion(ValueError):
    pass


def _aplicar(destino, datos: dict, prefijo: str):
    nombres = {f.name: f for f in fields(destino)}
    for clave, valor in datos.items():
        if clave not in nombres:
            raise ErrorConfiguracion(f"Opción desconocida: {prefijo}{clave}")
        actual = getattr(destino, clave)
        if is_dataclass(actual):
            if not isinstance(valor, dict):
                raise ErrorConfiguracion(f"[{prefijo}{clave}] debe ser una sección")
            _aplicar(actual, valor, f"{prefijo}{clave}.")
            continue
        tipo = type(actual)
        if tipo is float and isinstance(valor, int) and not isinstance(valor, bool):
            valor = float(valor)
        if not isinstance(valor, tipo) or (tipo is int and isinstance(valor, bool)):
            raise ErrorConfiguracion(
                f"{prefijo}{clave} debe ser {tipo.__name__}, no {type(valor).__name__}"
            )
        setattr(destino, clave, valor)


def validar(config: ConfigNodo) -> ConfigNodo:
    config.nodo.puerta = config.nodo.puerta.upper()
    if config.nodo.puerta not in PUERTAS_VALIDAS:
        raise ErrorConfiguracion("nodo.puerta debe ser EXTERIOR o INTERIOR")
    if not config.nodo.id.strip():
        raise ErrorConfiguracion("nodo.id no puede estar vacío")
    if config.servidor.api not in APIS_SERVIDOR:
        raise ErrorConfiguracion("servidor.api debe ser 'contrato' o 'guia'")
    if config.servidor.api == "guia" and config.comandos.habilitado:
        raise ErrorConfiguracion("La API 'guia' del Equipo 3 no tiene canal de órdenes: "
                                 "comandos.habilitado debe ser false")
    if config.sin_conexion.politica not in POLITICAS_SIN_CONEXION:
        raise ErrorConfiguracion("sin_conexion.politica debe ser 'cache' o 'denegar'")
    if not 1 <= config.sincronizacion.lote_maximo <= 100:
        raise ErrorConfiguracion("sincronizacion.lote_maximo debe estar entre 1 y 100")
    if config.servidor.tiempo_espera_s <= 0:
        raise ErrorConfiguracion("servidor.tiempo_espera_s debe ser mayor que 0")
    if bool(config.servidor.certificado_cliente) != bool(config.servidor.clave_cliente):
        raise ErrorConfiguracion(
            "servidor.certificado_cliente y servidor.clave_cliente van juntos"
        )
    config.servidor.url = config.servidor.url.rstrip("/")
    return config


def cargar(ruta: str | os.PathLike | None = None) -> ConfigNodo:
    """Lee el TOML indicado (o NODO_CONFIG). Sin archivo: valores por omisión."""
    ruta = ruta or os.environ.get("NODO_CONFIG")
    config = ConfigNodo()
    if ruta:
        ruta = Path(ruta)
        if not ruta.is_file():
            raise ErrorConfiguracion(f"No existe el archivo de configuración: {ruta}")
        with open(ruta, "rb") as archivo:
            try:
                datos = tomllib.load(archivo)
            except tomllib.TOMLDecodeError as error:
                raise ErrorConfiguracion(f"{ruta}: {error}") from error
        _aplicar(config, datos, "")
        config.ruta = str(ruta)
        _resolver_rutas(config, Path(ruta).resolve().parent.parent)
    return validar(config)


def _resolver_rutas(config: ConfigNodo, raiz: Path) -> None:
    """Certificados y claves con ruta relativa se buscan desde la raíz del
    repositorio, sin importar desde qué carpeta se ejecute el nodo."""
    for seccion, campos in (
        (config.servidor, ("ca", "certificado_cliente", "clave_cliente")),
        (config.api_local, ("certificado", "clave_privada")),
    ):
        for campo in campos:
            valor = getattr(seccion, campo)
            if valor and not Path(valor).is_absolute():
                setattr(seccion, campo, str(raiz / valor))


# ===================================================== una sola Raspberry
RUTA_SISTEMA_POR_OMISION = Path(__file__).resolve().parents[2] / "config" / "raspberry-unica.toml"


@dataclass
class ConfigSistema:
    """Los dos nodos lógicos (EXTERIOR e INTERIOR) en la única Raspberry.

    config/raspberry-unica.toml apunta a los dos archivos de nodo. Cada nodo
    conserva su puerta, token, política sin conexión y bandeja; comparten PIR,
    botones 1-4, LEDs y buzzer (los [pines] del PRIMER nodo) y cada uno indica
    el servo de su puerta. La parte física la maneja el Equipo 1 (carpeta
    `equipo1`, por omisión la copia en equipo1/ del repositorio).
    """
    nodos: list[ConfigNodo]
    puerta_inicial: str = "EXTERIOR"
    # Carpeta con los módulos del Equipo 1. Relativa a la carpeta del TOML.
    equipo1: str = ""
    ruta: str = ""

    @property
    def doble(self) -> bool:
        return len(self.nodos) > 1

    def nodo(self, puerta: str) -> ConfigNodo:
        return next(n for n in self.nodos if n.nodo.puerta == puerta)


_OPCIONES_SISTEMA = {"nodos": list, "puerta_inicial": str, "equipo1": str}
_OPCIONES_RETIRADAS = {
    "boton_cambio": "el botón 4 ya no cambia de puerta: la puerta se elige con el "
                    "primer botón de cada ciclo (1 = exterior, 2 = interior), como "
                    "en el programa del Equipo 1",
    "tiempo_puerta_abierta_s": "la puerta ya no se cierra por tiempo: la cierra el "
                               "Equipo 1 cuando el PIR detecta el cruce "
                               "(TIEMPO_PASO en equipo1/config.py)",
}


def cargar_sistema(ruta: str | os.PathLike | None = None) -> ConfigSistema:
    """Lee config/raspberry-unica.toml (o el indicado). Un archivo de nodo suelto
    se acepta solo para leerlo (pruebas del servicio); el programa del nodo
    exige las dos puertas."""
    ruta = Path(ruta or os.environ.get("NODO_CONFIG") or RUTA_SISTEMA_POR_OMISION)
    if not ruta.is_file():
        raise ErrorConfiguracion(f"No existe el archivo de configuración: {ruta}")
    with open(ruta, "rb") as archivo:
        try:
            datos = tomllib.load(archivo)
        except tomllib.TOMLDecodeError as error:
            raise ErrorConfiguracion(f"{ruta}: {error}") from error
    if "raspberry_unica" not in datos:
        config = cargar(ruta)
        return ConfigSistema([config], puerta_inicial=config.nodo.puerta, ruta=str(ruta))

    seccion = dict(datos["raspberry_unica"])
    for clave, motivo in _OPCIONES_RETIRADAS.items():
        if clave in seccion:
            raise ErrorConfiguracion(f"raspberry_unica.{clave} ya no existe: {motivo}. "
                                     f"Quítela de {ruta}.")
    desconocidas = set(seccion) - set(_OPCIONES_SISTEMA)
    if desconocidas or set(datos) - {"raspberry_unica"}:
        raise ErrorConfiguracion(
            f"Opción desconocida en {ruta}: {sorted(desconocidas or set(datos) - {'raspberry_unica'})}")
    for clave, tipo in _OPCIONES_SISTEMA.items():
        if clave in seccion and not isinstance(seccion[clave], tipo):
            raise ErrorConfiguracion(f"raspberry_unica.{clave} debe ser {tipo.__name__}")
    archivos = seccion.get("nodos")
    if not isinstance(archivos, list) or len(archivos) != 2:
        raise ErrorConfiguracion("raspberry_unica.nodos debe listar los dos archivos de nodo")
    nodos = [cargar(ruta.parent / a) for a in archivos]
    sistema = ConfigSistema(nodos, ruta=str(ruta))
    sistema.puerta_inicial = seccion.get("puerta_inicial", sistema.puerta_inicial)
    if seccion.get("equipo1"):
        carpeta = Path(seccion["equipo1"])
        sistema.equipo1 = str(carpeta if carpeta.is_absolute() else ruta.parent / carpeta)
    return validar_sistema(sistema)


def validar_sistema(sistema: ConfigSistema) -> ConfigSistema:
    """Dos nodos (EXTERIOR e INTERIOR), pines sin repetir y los mismos pines que
    usa el Equipo 1 en su config.py."""
    if not sistema.doble:
        return sistema
    puertas = [n.nodo.puerta for n in sistema.nodos]
    if sorted(puertas) != ["EXTERIOR", "INTERIOR"]:
        raise ErrorConfiguracion("Los dos nodos deben ser uno EXTERIOR y uno INTERIOR")
    if len({n.nodo.id for n in sistema.nodos}) != 2:
        raise ErrorConfiguracion("Los dos nodos deben tener distinto nodo.id")
    sistema.puerta_inicial = sistema.puerta_inicial.upper()
    if sistema.puerta_inicial not in puertas:
        raise ErrorConfiguracion("raspberry_unica.puerta_inicial debe ser EXTERIOR o INTERIOR")
    p = sistema.nodos[0].pines
    servos = [n.pines.servo for n in sistema.nodos]
    if servos[0] == servos[1]:
        raise ErrorConfiguracion("Cada puerta necesita su propio servo ([pines].servo)")
    usados = [p.pir, p.boton_1, p.boton_2, p.boton_3, p.boton_4,
              p.led_verde, p.led_rojo, p.buzzer] + servos
    if len(set(usados)) != len(usados):
        raise ErrorConfiguracion("Hay pines repetidos entre los dispositivos compartidos "
                                 "y los servos")

    from . import equipo1  # la configuración física es del Equipo 1
    try:
        diferencias = equipo1.verificar_pines(sistema, equipo1.cargar(sistema.equipo1 or None))
    except equipo1.ErrorEquipo1 as error:
        raise ErrorConfiguracion(str(error)) from error
    if diferencias:
        raise ErrorConfiguracion(
            "Los pines del nodo no coinciden con los del Equipo 1 (equipo1/config.py):\n  - "
            + "\n  - ".join(diferencias))
    return sistema


_actual: ConfigNodo | None = None
_sistema: ConfigSistema | None = None


def actual() -> ConfigNodo:
    """Configuración del nodo activo (o del único nodo)."""
    global _actual
    if _actual is None:
        _actual = sistema().nodos[0]
    return _actual


def sistema() -> ConfigSistema:
    global _sistema
    if _sistema is None:
        _sistema = ConfigSistema([_actual]) if _actual is not None else cargar_sistema()
    return _sistema


def establecer(config: "ConfigNodo | ConfigSistema | Noncde") -> None:
    """Fija la configuración del proceso (un nodo o el sistema completo)."""
    global _actual, _sistema
    if config is None:
        _actual = _sistema = None
    elif isinstance(config, ConfigSistema):
        _sistema = config
        _actual = config.nodo(config.puerta_inicial) if config.doble else config.nodos[0]
    else:
        _actual = config
        _sistema = ConfigSistema([config], puerta_inicial=config.nodo.puerta)