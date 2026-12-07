"""Entry point of the access control system (GUI and buttons in one program).

Flow: stabilize PIR -> wait for presence -> capture by one method
-> query MySQL -> indicate result and move servo -> back to rest.

Run from the src/ folder:
    python Main_code.py                  GUI and physical buttons
    python Main_code.py --solo-botones   physical buttons only; also works over SSH

v2 (nodo de acceso, ONE Raspberry for BOTH doors):
    --config ../config/raspberry-unica.toml the default (or NODO_CONFIG): the two
                                            logical nodes, EXTERIOR and INTERIOR
    --simulado                              GPIO simulated with the keyboard,
                                            to run on a laptop without a Pi
    --base-simulada                         test users 1111/1112/1113/1121 without
                                            MySQL (real Pi before the local DB is ready)

The physical part (servos, interlock, crossing, alarm, sounds) is Equipo 1's
code, unchanged, in ../equipo1. The first button of each cycle chooses the door
(1 = exterior, 2 = interior), as in Equipo 1's program. From the terminal:
estado, reset, cerrar/atorar/forzar <puerta> (Equipo 1 maintenance commands).

If the camera is unavailable, the graphical interface still opens.
The GUI handles the facial recognition failure and leaves the other
access methods available.

Modules:
    hardware.py       PIR and buttons of the node + Equipo 1 anteroom, process lock
    nodo/equipo1.py   loads Equipo 1's modules (equipo1/) and adapts them
    nodo/consola.py   Equipo 1 maintenance commands in the terminal
    access_logic.py   authorization decision against the database
    access_flow.py    capture/validation flow shared by both modes
    gui.py            Tkinter screens
    headless_mode.py  physical mode without a desktop

Extra dependencies: RPi.GPIO (python3-rpi-lgpio on a Pi 5), aplay (alsa-utils)
for Equipo 1's speaker and scripts_db/db_conexion.py. On Ubuntu, tkinter may
need the python3-tk package.
"""

import argparse
import logging

from nodo import config as config_nodo
from nodo import servicio as servicio_nodo

# gui / headless_mode are imported after loading the configuration, because
# hardware.py reads the pins from it (and --simulado must replace the GPIO
# modules before hardware.py imports them).
InterfazControlAcceso = tk = ModoBotones = TemporizadorFisico = None


def _importar_modos():
    """Imports the screen and physical modes (only the names still unset)."""
    import gui
    import headless_mode

    valores = {
        "InterfazControlAcceso": gui.InterfazControlAcceso,
        "tk": gui.tk,
        "ModoBotones": headless_mode.ModoBotones,
        "TemporizadorFisico": headless_mode.TemporizadorFisico,
    }
    for nombre, valor in valores.items():
        if globals()[nombre] is None:
            globals()[nombre] = valor

def iniciar_api_movil(app, config_api):
    if config_api is None or app._cerrando:
        return None

    try:
        from api.server import ServidorApiMovil

        servidor = ServidorApiMovil(
            app, obtener_estado_puerta=app.hardware.estado_esta_puerta, **config_api)
        servidor.iniciar()
        return servidor
    except (ImportError, OSError, ValueError) as error:
        print(f"[API MÓVIL] No se pudo iniciar HTTPS: {error}", flush=True)
        return None


def liberar_aplicacion(app, root, servidor_api=None):
    """Release hardware resources and destroy the application window."""
    if servidor_api is not None:
        servidor_api.cerrar()

    try:
        if app is not None and hasattr(app, "hardware"):
            app.hardware.cerrar_hardware()
    finally:
        if app is not None and hasattr(app, "hardware"):
            app.hardware.limpiar_lock()

        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass


def ejecutar_solo_botones(config_api=None):
    """Run the physical button mode without the graphical interface."""
    if ModoBotones is None:
        _importar_modos()
    print("[MODO] Acceso físico activo. Ctrl+C para cerrar.", flush=True)

    root = TemporizadorFisico()
    app = ModoBotones.__new__(ModoBotones)
    servidor_api = None

    try:
        app.__init__(root)
        servidor_api = iniciar_api_movil(app, config_api)
        root.mainloop()
    except KeyboardInterrupt:
        print("Programa detenido por el usuario.", flush=True)
    finally:
        liberar_aplicacion(app, root, servidor_api)


def ejecutar_interfaz(config_api=None):
    """Run the GUI and return True if physical fallback is needed."""
    if InterfazControlAcceso is None:
        _importar_modos()
    if tk is None:
        print(
            "[INTERFAZ] Tkinter no está disponible. "
            "Se usará el modo físico.",
            flush=True,
        )
        return True

    root = None
    app = None
    servidor_api = None
    fallback = False

    try:
        root = tk.Tk()
        root.withdraw()  # Shown only after PIR stabilization and rest.

        def error_interfaz(tipo, error, traza):
            nonlocal fallback

            print(
                "[INTERFAZ] Falló una operación de pantalla:",
                error,
                flush=True,
            )
            print(
                "[MODO] Se cancelará el intento actual y se reiniciará "
                "en modo físico.",
                flush=True,
            )
            fallback = True
            root.quit()

        root.report_callback_exception = error_interfaz

        app = InterfazControlAcceso.__new__(InterfazControlAcceso)
        app.__init__(root)
        servidor_api = iniciar_api_movil(app, config_api)
        root.mainloop()

    except tk.TclError as error:
        print("[INTERFAZ] No se pudo usar la pantalla:", error, flush=True)
        fallback = True
    except KeyboardInterrupt:
        print("Programa detenido por el usuario.", flush=True)
    finally:
        liberar_aplicacion(app, root, servidor_api)

    return fallback


def main():
    parser = argparse.ArgumentParser(
        description="Nodo de acceso (Raspberry Pi)"
    )
    parser.add_argument("--config", help="config/raspberry-unica.toml (por omisión) "
                                         "o la variable NODO_CONFIG")
    parser.add_argument(
        "--simulado",
        action="store_true",
        help="GPIO simulado con el teclado (para probar sin Raspberry)",
    )
    parser.add_argument(
        "--base-simulada",
        action="store_true",
        help="Usuarios de prueba 1111/1112/1113/1121 sin MySQL (pruebas en la "
             "Raspberry mientras la base local no esté lista)",
    )
    parser.add_argument("-v", "--detallado", action="store_true",
                        help="Mostrar también los mensajes de depuración")
    parser.add_argument(
        "--solo-botones",
        action="store_true",
        help="Ejecutar el controlador en modo físico sin interfaz gráfica",
    )
    parser.add_argument(
        "--api-host",
        help="Dirección IP local donde escuchará el servidor HTTPS",
    )
    parser.add_argument("--api-cert", help="Ruta al certificado HTTPS en PEM")
    parser.add_argument("--api-key", help="Ruta a la clave privada HTTPS en PEM")

    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.detallado else logging.INFO,
                        format="%(message)s")
    try:
        sistema = config_nodo.cargar_sistema(args.config)
    except config_nodo.ErrorConfiguracion as error:
        parser.error(str(error))
    if not sistema.doble:
        parser.error("Hay UNA sola Raspberry para las dos puertas: use "
                     "config/raspberry-unica.toml (o un archivo con [raspberry_unica]), "
                     "no un archivo de nodo suelto.")
    config_nodo.establecer(sistema)
    config = sistema.nodos[0]  # dispositivos compartidos y API local

    from nodo import consola
    teclas_simuladas = None
    if args.simulado:
        from nodo import gpio_simulado
        gpio_simulado.instalar(config.pines, teclado=False,
                               servos={n.pines.servo: n.nodo.puerta for n in sistema.nodos})
        teclas_simuladas = gpio_simulado.procesar_teclas
    import importlib.util
    if args.base_simulada or (args.simulado and importlib.util.find_spec("mysql") is None):
        from nodo import base_local_simulada
        base_local_simulada.instalar()
    _importar_modos()
    if args.simulado:
        import hardware
        hardware.TIEMPO_ESTABILIZACION_PIR = 3  # en la laptop no hace falta esperar 30 s

    try:
        nodos = [servicio_nodo.NodoAcceso(c) for c in sistema.nodos]
    except (ValueError, OSError) as error:
        parser.error(f"No se pudo preparar la conexión con el servidor: {error}")
    servicio_nodo.establecer(nodos, activa=sistema.puerta_inicial)
    for nodo in nodos:
        nodo.iniciar()
    print("[RASPBERRY ÚNICA] Dos puertas: " + ", ".join(
        f"{n.puerta} ({n.config.nodo.id}, servo GPIO {n.config.pines.servo})" for n in nodos),
        flush=True)
    # Maintenance commands (and the simulated keys) from the terminal.
    consola.iniciar(teclas_simuladas)

    # The API options can come from the TOML ([api_local]) or the command line.
    if not any((args.api_host, args.api_cert, args.api_key)) and config.api_local.host:
        args.api_host = config.api_local.host
        args.api_cert = config.api_local.certificado
        args.api_key = config.api_local.clave_privada

    opciones_api = (args.api_host, args.api_cert, args.api_key)
    if any(opciones_api) and not all(opciones_api):
        parser.error("--api-host, --api-cert y --api-key deben usarse juntos")

    config_api = None
    if all(opciones_api):
        config_api = {
            "host": args.api_host,
            "puerto": config.api_local.puerto,
            "certificado": args.api_cert,
            "clave_privada": args.api_key,
        }

    try:
        if args.solo_botones:
            ejecutar_solo_botones(config_api)
        elif ejecutar_interfaz(config_api):
            ejecutar_solo_botones(config_api)
    finally:
        for nodo in nodos:
            nodo.detener()
            pendientes = nodo.almacen.pendientes()
            if pendientes:
                print(f"[{nodo.config.nodo.id}] {pendientes} evento(s) quedan en la bandeja; se "
                      "enviarán la próxima vez que el nodo arranque con conexión.", flush=True)


if __name__ == "__main__":
    main()