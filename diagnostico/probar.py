"""Pruebas de hardware y red del nodo, para el Equipo 1.

Cada prueba es independiente del programa principal (no hace falta MySQL ni el
servidor central, salvo la prueba de red). Detener el programa principal antes
de probar (solo un proceso puede usar los GPIO):

    sudo systemctl stop nodo-acceso        # si está instalado como servicio

Uso (desde la carpeta del repositorio):

    python3 diagnostico/probar.py pines                 mapa de pines configurado
    python3 diagnostico/probar.py botones               muestra cada pulsación
    python3 diagnostico/probar.py pir                   cambios del sensor PIR
    python3 diagnostico/probar.py salidas               LEDs y buzzer
    python3 diagnostico/probar.py servo                 los dos servos a 0° y 140° (Equipo 1)
    python3 diagnostico/probar.py equipo1               capa física del Equipo 1 y sus pines
    python3 diagnostico/probar.py camara                toma una foto de prueba
    python3 diagnostico/probar.py red                   conexión con el servidor central
    python3 diagnostico/probar.py todo                  todas las anteriores, una tras otra
    python3 diagnostico/probar.py contrato              el servidor responde como lo acordado
                                                        (simulado o el del Equipo 3)

Opciones: --config config/raspberry-unica.toml (por omisión, o NODO_CONFIG) y
--simulado para ensayar en una laptop. Una sola Raspberry para las dos puertas.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from nodo import config as config_mod  # noqa: E402
from nodo import equipo1 as equipo1_mod  # noqa: E402

GPIO = None
CONFIG: config_mod.ConfigNodo | None = None
SISTEMA: config_mod.ConfigSistema | None = None


def titulo(texto):
    print(f"\n=== {texto} " + "=" * max(0, 60 - len(texto)), flush=True)


def ok(texto):
    print(f"  [OK]    {texto}", flush=True)


def falla(texto):
    print(f"  [FALLA] {texto}", flush=True)


def aviso(texto):
    print(f"  [AVISO] {texto}", flush=True)


def preguntar(texto) -> bool:
    try:
        return input(f"  ¿{texto}? [s/n] ").strip().lower().startswith("s")
    except EOFError:
        return False


def preparar_gpio(simulado: bool):
    global GPIO
    if simulado:
        from nodo import gpio_simulado
        gpio_simulado.instalar(CONFIG.pines,
                               servos={n.pines.servo: n.nodo.puerta for n in SISTEMA.nodos})
    try:
        import RPi.GPIO as _GPIO
    except ImportError as error:
        falla(f"No se pudo importar la biblioteca GPIO ({error}).")
        print("        En la Raspberry: sudo apt install python3-rpi-lgpio")
        print("        En una laptop: agregar --simulado")
        sys.exit(2)
    GPIO = _GPIO
    equipo1_mod.silenciar_pwm_al_cerrar(GPIO)
    GPIO.setwarnings(False)
    GPIO.setmode(GPIO.BCM)


# ------------------------------------------------------------------ pruebas
def prueba_pines(_args):
    titulo("Mapa de pines (numeración BCM)")
    p = CONFIG.pines
    filas = [("Sensor PIR", p.pir, "entrada"),
             ("Botón 1 (exterior / 1)", p.boton_1, "entrada, pull-up"),
             ("Botón 2 (interior / 2)", p.boton_2, "entrada, pull-up"),
             ("Botón 3 (dígito 3)", p.boton_3, "entrada, pull-up"),
             ("Botón 4 (dígito 4)", p.boton_4, "entrada, pull-up"),
             ("LED verde", p.led_verde, "salida"), ("LED rojo", p.led_rojo, "salida"),
             ("Buzzer", p.buzzer, "salida")]
    for n in SISTEMA.nodos:
        filas.append((f"Servo puerta {n.nodo.puerta.lower()}", n.pines.servo, "salida PWM 50 Hz"))
    for nombre, pin, modo in filas:
        print(f"  {nombre:<26} GPIO {pin:<3} {modo}")
    usados = [f[1] for f in filas]
    repetidos = {x for x in usados if usados.count(x) > 1}
    if repetidos:
        falla(f"Pines repetidos: {sorted(repetidos)}")
        return False
    ok("Sin pines repetidos")
    return True


def prueba_botones(args):
    titulo("Botones")
    p = CONFIG.pines
    pines = {p.boton_1: "1", p.boton_2: "2", p.boton_3: "3", p.boton_4: "4"}
    for pin in pines:
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    atascados = [pines[p] for p in pines if GPIO.input(p) == GPIO.LOW]
    if atascados:
        falla(f"Botón(es) {atascados} leen PRESIONADO sin tocarlos: revisar cableado/pull-up")
    print(f"  Presiona cada botón ({', '.join(sorted(pines.values()))}). "
          f"Termina en {args.segundos} s o con Ctrl+C.")
    vistos, anteriores = set(), {p: GPIO.input(p) for p in pines}
    fin = time.time() + args.segundos
    try:
        while time.time() < fin and len(vistos) < len(pines) or (args.continuo and time.time() < fin):
            for pin, nombre in pines.items():
                nivel = GPIO.input(pin)
                if nivel != anteriores[pin]:
                    estado = "PRESIONADO (LOW)" if nivel == GPIO.LOW else "liberado (HIGH)"
                    print(f"  Botón {nombre} / GPIO {pin}: {estado}", flush=True)
                    if nivel == GPIO.LOW:
                        vistos.add(nombre)
                    anteriores[pin] = nivel
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    faltan = sorted(set(pines.values()) - vistos)
    if faltan:
        falla(f"No se detectó el/los botón(es) {faltan}")
        return False
    ok(f"Los {len(pines)} botones responden")
    return not atascados


def prueba_pir(args):
    titulo("Sensor PIR")
    pin = CONFIG.pines.pir
    GPIO.setup(pin, GPIO.IN)
    print("  El PIR necesita ~30 s para estabilizarse después de energizarlo.")
    print(f"  Muévete frente al sensor y luego quédate quieto. Duración: {args.segundos} s.")
    anterior, cambios, inicio = None, 0, time.time()
    try:
        while time.time() - inicio < args.segundos:
            nivel = GPIO.input(pin)
            if nivel != anterior:
                cambios += 1
                print(f"  t={time.time() - inicio:6.1f} s  "
                      f"{'PRESENCIA (HIGH)' if nivel else 'reposo (LOW)'}", flush=True)
                anterior = nivel
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    if cambios < 2:
        falla("El PIR no cambió de estado. Revisar alimentación (5 V), GPIO y el tiempo "
              "de estabilización.")
        return False
    ok(f"El PIR cambió de estado {cambios - 1} vez/veces")
    return True


def prueba_salidas(_args):
    titulo("LEDs y buzzer")
    p = CONFIG.pines
    for pin in (p.led_verde, p.led_rojo, p.buzzer):
        GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
    resultados = []
    for nombre, pin, duracion in (("LED verde", p.led_verde, 1.5), ("LED rojo", p.led_rojo, 1.5)):
        print(f"  Encendiendo {nombre} (GPIO {pin})...", flush=True)
        GPIO.output(pin, GPIO.HIGH)
        time.sleep(duracion)
        GPIO.output(pin, GPIO.LOW)
        resultados.append(preguntar(f"Se encendió el {nombre}"))
    print(f"  Buzzer (GPIO {p.buzzer}): tres pitidos...", flush=True)
    for _ in range(3):
        GPIO.output(p.buzzer, GPIO.HIGH)
        time.sleep(0.15)
        GPIO.output(p.buzzer, GPIO.LOW)
        time.sleep(0.15)
    resultados.append(preguntar("Sonaron tres pitidos"))
    if all(resultados):
        ok("Salidas correctas")
        return True
    falla("Alguna salida no respondió: revisar polaridad del LED, resistencia y GPIO")
    return False


def prueba_servo(_args):
    """Mueve cada servo con el código del Equipo 1 (equipo1/hardware.py):
    0° (cerrada) -> 140° (abierta) -> 0°, con sus ciclos de trabajo."""
    titulo("Servos (calibración del Equipo 1)")
    e1 = equipo1_mod.cargar(SISTEMA.equipo1 or None)
    c = e1.config
    hw = e1.hardware.HardwareReal()
    resultados = []
    try:
        for puerta in ("exterior", "interior"):
            for etiqueta, angulo in (("CERRADA", c.ANGULO_CERRADA), ("ABIERTA", c.ANGULO_ABIERTA),
                                     ("CERRADA", c.ANGULO_CERRADA)):
                print(f"  Puerta {puerta} (GPIO {c.SERVOS[puerta]}): {etiqueta} {angulo}° "
                      f"(ciclo {e1.hardware.duty_de_angulo(angulo):.2f} %)", flush=True)
                hw.servo_angulo(puerta, angulo)
                time.sleep(max(c.TIEMPO_MOVIMIENTO, 1.0))
                hw.servo_soltar(puerta)
            resultados.append(preguntar(f"La puerta {puerta} abrió a {c.ANGULO_ABIERTA}° y "
                                        f"regresó a {c.ANGULO_CERRADA}°"))
    finally:
        hw.limpiar()
    if all(resultados):
        ok("Servos correctos")
        return True
    falla("Revisar alimentación del servo (5 V externos, tierra común con la Raspberry) o "
          "calibrar SERVO_DUTY_0 / SERVO_DUTY_180 en equipo1/config.py (Equipo 1)")
    return False


def prueba_equipo1(_args):
    titulo("Capa física del Equipo 1")
    try:
        e1 = equipo1_mod.cargar(SISTEMA.equipo1 or None)
    except equipo1_mod.ErrorEquipo1 as error:
        falla(str(error))
        return False
    c = e1.config
    ok(f"Módulos cargados de {e1.carpeta}")
    print(f"  Ángulos: cerrada {c.ANGULO_CERRADA}°, abierta {c.ANGULO_ABIERTA}°. "
          f"Cierre {c.TIEMPO_PASO} s después del cruce en el PIR.")
    print(f"  Puertas que requieren presencia: {', '.join(sorted(c.PUERTAS_REQUIEREN_PRESENCIA))}")
    diferencias = equipo1_mod.verificar_pines(SISTEMA, e1)
    for d in diferencias:
        falla(d)
    if diferencias:
        return False
    ok("Los pines del nodo coinciden con equipo1/config.py")
    faltan = [n for n in ("exito", "error", "fallo")
              if not Path(getattr(c, f"AUDIO_{n.upper()}")).is_file()]
    if faltan:
        falla(f"Faltan sonidos: {', '.join(f'{n}.wav' for n in faltan)}")
        return False
    print(f"  Bocina: se busca «{c.AUDIO_TARJETA}» en `aplay -l` (equipo1/config.py).")
    print("  Para oír los sonidos: cd equipo1 && python3 audio.py exito")
    ok("Sonidos exito.wav, error.wav y fallo.wav presentes")
    return True


def prueba_camara(_args):
    titulo("Cámara")
    try:
        import cv2
    except ImportError:
        falla("OpenCV no está instalado (python3-opencv)")
        return False
    captura = cv2.VideoCapture(0)
    try:
        if not captura.isOpened():
            falla("No se pudo abrir la cámara 0")
            return False
        for _ in range(5):  # descartar los primeros cuadros (exposición)
            captura.read()
        leido, cuadro = captura.read()
    finally:
        captura.release()
    if not leido:
        falla("La cámara abrió pero no entregó imagen")
        return False
    ruta = RAIZ / "datos" / "prueba_camara.jpg"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(ruta), cuadro)
    alto, ancho = cuadro.shape[:2]
    ok(f"Imagen {ancho}x{alto} guardada en {ruta}")
    # Modelos del reconocimiento facial (src/reconocimiento_facial/comparacion.py).
    sys.path.insert(0, str(RAIZ / "src"))
    try:
        from reconocimiento_facial.comparacion import SFACE, YUNET
    except Exception:                       # sin base local: solo se revisan rutas
        carpeta = Path(os.environ.get("MODELOS_FACIALES_DIR", Path.home() / "modelos"))
        YUNET, SFACE = carpeta / "yunet.onnx", carpeta / "sface.onnx"
    faltan = [str(m) for m in (YUNET, SFACE) if not Path(m).is_file()]
    if faltan:
        falla("Faltan los modelos del rostro: " + ", ".join(faltan)
              + ". Se descargan con ./despliegue/instalar.sh")
        return False
    try:
        cv2.FaceDetectorYN.create(str(YUNET), "", (ancho, alto))
        cv2.FaceRecognizerSF.create(str(SFACE), "")
    except Exception as error:
        falla(f"OpenCV no pudo cargar los modelos del rostro: {error}")
        return False
    ok(f"Modelos del rostro cargados ({YUNET.parent})")
    return True


def prueba_red(_args):
    titulo("Red y servidor central")
    url = CONFIG.servidor.url
    partes = urlparse(url)
    host, puerto = partes.hostname, partes.port or (443 if partes.scheme == "https" else 80)
    print(f"  Nodo: {CONFIG.nodo.id} ({CONFIG.nodo.puerta})   Equipo: {socket.gethostname()}")
    print(f"  Servidor: {url}")
    try:
        ip = socket.gethostbyname(host)
        ok(f"{host} resuelve a {ip}")
    except OSError as error:
        falla(f"No se resuelve {host}: {error}. Revisar el nombre o usar la IP.")
        return False
    try:
        inicio = time.perf_counter()
        with socket.create_connection((ip, puerto), timeout=3):
            pass
        ok(f"Puerto TCP {puerto} abierto ({(time.perf_counter() - inicio) * 1000:.1f} ms)")
    except OSError as error:
        falla(f"No se pudo conectar a {ip}:{puerto}: {error}. ¿Servidor encendido? ¿Firewall/VLAN?")
        return False
    from nodo.cliente_central import ClienteCentral, ErrorSolicitud, ServidorNoDisponible
    cliente = ClienteCentral(CONFIG.servidor, CONFIG.nodo.id)
    try:
        inicio = time.perf_counter()
        sano = cliente.salud()
        ms = (time.perf_counter() - inicio) * 1000
        (ok if sano else falla)(f"GET /api/v1/health -> {'ok' if sano else 'respuesta inesperada'} "
                                f"({ms:.1f} ms)")
        if ms > CONFIG.servidor.tiempo_espera_s * 1000 * 0.5:
            aviso("La respuesta está cerca del tiempo de espera configurado")
        return sano
    except ErrorSolicitud as error:
        falla(f"El servidor rechazó la solicitud: {error} (¿token del nodo?)")
    except ServidorNoDisponible as error:
        falla(f"Sin respuesta útil: {error} (¿certificado/CA? ¿ruta /api/v1?)")
    return False


# Valores acordados con el Equipo 3 (docs/CONTRATO_API.md). El nodo solo abre
# con "authorized"; cualquier otro valor, o uno desconocido, no abre.
DECISIONES = ("authorized", "no permission", "not recognized", "system error")
RESULTADOS = DECISIONES + ("door opened", "interlock blocked", "opening failed", "no presence",
                          "alarm active")
METODOS = ("buttons", "GUI", "facial", "mobile")


def prueba_contrato(args):
    """Revisa que el servidor configurado responda como espera el nodo.

    Sirve igual con el servidor simulado y con el del Equipo 3: si aquí todo
    sale OK, la parte del Equipo 1 y del Equipo 2 sigue funcionando sin tocar
    código. Registra en la bitácora del servidor 1 o 2 intentos de prueba por
    puerta (y un evento, salvo con --sin-evento).
    """
    import uuid
    from nodo.cliente_central import (ClienteCentral, ErrorCredencial, ErrorSolicitud,
                                      ServidorNoDisponible)
    from nodo.servicio import ahora_utc

    titulo("Contrato con el servidor central")
    todo_bien = True

    def mal(texto):
        nonlocal todo_bien
        todo_bien = False
        falla(texto)

    for nodo in SISTEMA.nodos:
        cfg = nodo.servidor
        print(f"\n  --- {nodo.nodo.id} ({nodo.nodo.puerta}) -> {cfg.url}  api = {cfg.api}")
        if not cfg.token:
            if cfg.token_archivo:
                aviso(f"Falta {cfg.token_archivo}: correr ./despliegue/configurar_servidor.sh")
            else:
                aviso("Sin token en [servidor] token: el servidor del Equipo 3 lo va a pedir")
        cliente = ClienteCentral(cfg, nodo.nodo.id)

        # 1. Salud
        try:
            if cliente.salud():
                ok("Salud: el servidor responde")
            else:
                mal("Salud: respuesta inesperada (se esperaba {\"status\": \"ok\"})")
        except ErrorCredencial as error:
            mal(f"Salud: credencial rechazada ({error}). Revisar el token de este nodo")
            continue
        except (ErrorSolicitud, ServidorNoDisponible) as error:
            mal(f"Salud: sin respuesta útil ({error}). Revisar url, puerto 8443, CA y /api/v1")
            continue

        # 2. Solicitud de acceso con un usuario de prueba
        request_id = str(uuid.uuid4())
        user_id = None
        try:
            inicio = time.perf_counter()
            decision = cliente.autorizar(request_id, nodo.nodo.puerta, "buttons",
                                         args.identificador)
            ms = (time.perf_counter() - inicio) * 1000
            if decision.result in DECISIONES:
                ok(f"Solicitud de {args.identificador}: \"{decision.result}\" ({ms:.0f} ms)")
            else:
                mal(f"Solicitud: result = {decision.result!r} no está en la lista acordada "
                    f"{DECISIONES}. El nodo lo trata como error y NO abre")
            if ms > cfg.tiempo_espera_s * 1000:
                mal(f"Tardó más que tiempo_espera_s ({cfg.tiempo_espera_s} s): el nodo "
                    "decidiría sin conexión")
            elif ms > cfg.tiempo_espera_s * 500:
                aviso("La respuesta está cerca del tiempo de espera")
            if cfg.api == "contrato":
                if decision.request_id != request_id:
                    aviso(f"requestId distinto del enviado ({decision.request_id})")
                user_id = decision.user_id
                if decision.result == "authorized" and user_id is None:
                    aviso("No regresa userId (entero): sin él, la caché sin conexión no "
                          "guarda el usuario y los eventos van con userId null")
        except ErrorCredencial as error:
            mal(f"Solicitud: credencial rechazada ({error})")
        except ErrorSolicitud as error:
            mal(f"Solicitud: el servidor rechazó el formato ({error}). Comparar con "
                "docs/CONTRATO_API.md")
        except ServidorNoDisponible as error:
            mal(f"Solicitud: respuesta inválida ({error})")

        # 3. Usuario inexistente
        try:
            decision = cliente.autorizar(str(uuid.uuid4()), nodo.nodo.puerta, "buttons", "0000")
            if decision.result in ("not recognized", "no permission"):
                ok(f"Usuario inexistente 0000: \"{decision.result}\" (no abre)")
            elif decision.result == "authorized":
                mal("Usuario inexistente 0000 fue AUTORIZADO")
            else:
                aviso(f"Usuario inexistente 0000: \"{decision.result}\" (no abre, pero se "
                      "esperaba \"not recognized\")")
        except (ErrorCredencial, ErrorSolicitud, ServidorNoDisponible) as error:
            aviso(f"Usuario inexistente: {error}")

        # 4. El token de esta puerta no debe servir para la otra
        otras = [n.nodo.puerta for n in SISTEMA.nodos if n.nodo.puerta != nodo.nodo.puerta]
        if otras and cfg.api == "contrato":
            try:
                decision = cliente.autorizar(str(uuid.uuid4()), otras[0], "buttons",
                                             args.identificador)
                aviso(f"El token de {nodo.nodo.id} sirvió para la puerta {otras[0]} "
                      f"(\"{decision.result}\"); lo acordado es 403")
            except ErrorCredencial:
                ok(f"El token de esta puerta no sirve para {otras[0]} (403)")
            except (ErrorSolicitud, ServidorNoDisponible) as error:
                aviso(f"Puerta ajena: respuesta distinta de 403 ({error})")

        # 5. Presencia para la app (Equipo 4, C3)
        if nodo.presencia.reportar and cliente.reporta_presencia:
            try:
                cliente.reportar_presencia(nodo.nodo.puerta, False)
                ok("Presencia: el servidor acepta el reporte del PIR de esta puerta")
            except ErrorCredencial as error:
                mal(f"Presencia: credencial rechazada ({error})")
            except (ErrorSolicitud, ServidorNoDisponible) as error:
                aviso(f"Presencia: {error}. Si el servidor no tiene la ruta, poner "
                      "[presencia] reportar = false en el TOML de este nodo")

        # 6. Sincronización de eventos (bandeja sin conexión y resultado físico)
        if not cliente.sincroniza:
            aviso("Esta API no tiene /events/sync: los eventos se guardan en la Raspberry")
        elif args.sin_evento:
            aviso("Sincronización no probada (--sin-evento)")
        else:
            evento = {"eventId": str(uuid.uuid4()), "userId": user_id,
                      "door": nodo.nodo.puerta, "occurredAt": ahora_utc(),
                      "accessMethod": "buttons", "result": "no presence"}
            try:
                r1 = cliente.sincronizar([evento])
                r2 = cliente.sincronizar([evento])   # reenvío: no debe duplicarse
                if evento["eventId"] in r1["confirmed"] and evento["eventId"] in r2["confirmed"]:
                    ok("Sincronización: evento confirmado y el reenvío también (sin duplicar)")
                elif evento["eventId"] in r1["confirmed"]:
                    aviso(f"El reenvío del mismo evento no se confirmó: {r2}. El nodo lo "
                          "apartaría en vez de darlo por entregado")
                else:
                    mal(f"Sincronización: el evento no aparece en confirmed: {r1}")
            except ErrorCredencial as error:
                mal(f"Sincronización: credencial rechazada ({error})")
            except ErrorSolicitud as error:
                mal(f"Sincronización: formato rechazado ({error})")
            except ServidorNoDisponible as error:
                mal(f"Sincronización: respuesta inválida ({error}); se espera "
                    "{\"confirmed\": [...], \"failed\": [...]}")

        # 7. Órdenes de la app
        if nodo.comandos.habilitado:
            try:
                comandos = cliente.esperar_comandos(0)
                ok(f"Órdenes de la app: la ruta responde ({len(comandos)} pendientes)")
            except ErrorSolicitud as error:
                aviso(f"Órdenes de la app: {error}. Si el servidor no las tiene, poner "
                      "[comandos] habilitado = false en el TOML de este nodo")
            except (ErrorCredencial, ServidorNoDisponible) as error:
                aviso(f"Órdenes de la app: {error}")
    return todo_bien


PRUEBAS = {
    "pines": (prueba_pines, False), "botones": (prueba_botones, True),
    "pir": (prueba_pir, True), "salidas": (prueba_salidas, True),
    "servo": (prueba_servo, True), "equipo1": (prueba_equipo1, False),
    "camara": (prueba_camara, False), "red": (prueba_red, False),
    "contrato": (prueba_contrato, False),
}
# 'todo' no incluye 'contrato' porque escribe en la bitácora del servidor.
EN_TODO = [n for n in PRUEBAS if n != "contrato"]


def main():
    global CONFIG, SISTEMA
    p = argparse.ArgumentParser(description="Diagnóstico de hardware y red del nodo")
    p.add_argument("prueba", choices=[*PRUEBAS, "todo"])
    p.add_argument("--config", help="config/raspberry-unica.toml (por omisión) o NODO_CONFIG")
    p.add_argument("--simulado", action="store_true", help="GPIO simulado (laptop)")
    p.add_argument("--segundos", type=float, default=30.0,
                   help="duración de las pruebas de entrada (botones, pir)")
    p.add_argument("--continuo", action="store_true",
                   help="botones: seguir mostrando pulsaciones hasta agotar el tiempo")
    p.add_argument("--identificador", default="1111",
                   help="contrato: usuario de prueba que exista en el servidor")
    p.add_argument("--sin-evento", action="store_true",
                   help="contrato: no enviar el evento de prueba a /events/sync")
    args = p.parse_args()
    try:
        SISTEMA = config_mod.cargar_sistema(args.config)
    except config_mod.ErrorConfiguracion as error:
        falla(str(error))
        sys.exit(2)
    config_mod.establecer(SISTEMA)
    CONFIG = SISTEMA.nodos[0]
    nombres = EN_TODO if args.prueba == "todo" else [args.prueba]
    if any(PRUEBAS[n][1] for n in nombres):
        preparar_gpio(args.simulado)
    resultados = {}
    try:
        for nombre in nombres:
            try:
                resultados[nombre] = PRUEBAS[nombre][0](args)
            except Exception as error:  # una prueba rota no debe detener las demás
                falla(f"{nombre}: {type(error).__name__}: {error}")
                resultados[nombre] = False
    finally:
        if GPIO is not None:
            GPIO.cleanup()
    titulo("Resumen")
    for nombre, exito in resultados.items():
        print(f"  {'OK   ' if exito else 'FALLA'}  {nombre}")
    sys.exit(0 if all(resultados.values()) else 1)


if __name__ == "__main__":
    main()
