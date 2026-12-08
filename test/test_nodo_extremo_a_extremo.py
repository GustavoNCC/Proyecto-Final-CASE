"""Prueba de extremo a extremo SIN Raspberry, con UNA Raspberry para las dos puertas.

Corre el programa real del nodo (headless_mode + access_flow + hardware +
access_logic + nodo.servicio) con GPIO simulado, la capa física del Equipo 1 sin
cambios (equipo1/) y el servidor central simulado que exige el token de cada
puerta. Sigue el plan de pruebas del Equipo 1 con los medios del Equipo 2:

    selección de puerta con el primer botón (3 -> error.wav), captura cancelada,
    exterior abre a 140° y cierra al detectar el cruce, interbloqueo, interior sin
    presencia, interior con presencia, alarma por ambas abiertas y reset,
    orden de la app y servidor caído (interior no abre, exterior con caché).

Tarda ~50 s porque respeta los 4 s de la pantalla de resultado del prototipo.
"""
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

from nodo import config as config_mod
from nodo import consola, equipo1
from nodo import gpio_simulado
from nodo import servicio as servicio_nodo
from nodo.almacen import Almacen
from servidor_simulado.servidor import crear_servidor

USUARIOS_LOCALES = {  # base local del nodo (prototipo): identificador -> datos
    "1111": {"id_usuario": 1, "identificador": "1111", "nombre": "Usuario General Prueba",
             "clave": "123123", "activo": 1, "nombre_rol": "Usuario general",
             "permiso_apertura": 1, "permiso_administracion": 0},
    "1121": {"id_usuario": 4, "identificador": "1121", "nombre": "Usuario Sin Permisos",
             "clave": "321321", "activo": 1, "nombre_rol": "Sin permisos",
             "permiso_apertura": 0, "permiso_administracion": 0},
}

SERVO = {"EXTERIOR": 26, "INTERIOR": 13}
LED_VERDE, LED_ROJO = 23, 24


def base_local_falsa():
    m = types.ModuleType("scripts_db.db_conexion")

    def buscar_usuario(identificador, clave):
        u = USUARIOS_LOCALES.get(identificador)
        return dict(u) if u and u["clave"] == clave else None

    def por_id(id_usuario):
        return next((dict(u) for u in USUARIOS_LOCALES.values()
                     if u["id_usuario"] == id_usuario), None)

    m.buscar_usuario = buscar_usuario
    m.obtener_permisos_por_usuario = por_id
    m.obtener_identificador = por_id
    m.registrar_intento = lambda *a: None
    return m


class PruebaExtremoAExtremo(unittest.TestCase):
    def setUp(self):
        self.servidor = crear_servidor("127.0.0.1", 0, exigir_token=True)
        url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

        sistema = config_mod.cargar_sistema("config/raspberry-unica.toml")
        for n in sistema.nodos:
            n.servidor.url, n.servidor.ca = url, ""
            n.servidor.token = f"token-demo-{n.nodo.puerta.lower()}"
            n.servidor.tiempo_espera_s = 0.5
            n.sincronizacion.intervalo_s = 0.2
            n.sincronizacion.reintento_maximo_s = 0.5
            n.comandos.habilitado, n.comandos.espera_larga_s = True, 1.0
        config_mod.establecer(sistema)
        self.addCleanup(config_mod.establecer, None)

        # Tiempos del Equipo 1 acortados para la prueba (su lógica no cambia).
        self.e1 = equipo1.cargar()
        tiempos = {"TIEMPO_MOVIMIENTO": 0.05, "TIEMPO_PASO": 0.3, "TIEMPO_INDICADOR": 0.6,
                   "INTERVALO_SUPERVISOR": 0.02, "TIEMPO_CAPTURA": 0.6}
        for nombre, valor in tiempos.items():
            parche = patch.object(self.e1.config, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        self.abierta = round(self.e1.hardware.duty_de_angulo(self.e1.config.ANGULO_ABIERTA) * 200)
        self.cerrada = round(self.e1.hardware.duty_de_angulo(self.e1.config.ANGULO_CERRADA) * 200)

        # Módulos del programa importados desde cero con el GPIO simulado.
        nombres = ("hardware", "access_logic", "access_flow", "headless_mode")
        parche = patch.dict(sys.modules, {"scripts_db.db_conexion": base_local_falsa(),
                                          **{m: None for m in nombres}})
        parche.start()
        self.addCleanup(parche.stop)
        for m in nombres:
            del sys.modules[m]
        gpio_simulado.ESTADO = gpio_simulado.EstadoSimulado()
        gpio_simulado.ESTADO.silencioso = True
        gpio_simulado.instalar(sistema.nodos[0].pines, teclado=False,
                               servos={n.pines.servo: n.nodo.puerta for n in sistema.nodos})
        import hardware
        hardware.TIEMPO_ESTABILIZACION_PIR = 0
        from headless_mode import ModoBotones, TemporizadorFisico

        self.nodos = {n.nodo.puerta: servicio_nodo.NodoAcceso(n, almacen=Almacen(":memory:"))
                      for n in sistema.nodos}
        servicio_nodo.establecer(list(self.nodos.values()), activa="EXTERIOR")
        self.addCleanup(servicio_nodo.establecer, None)
        for n in self.nodos.values():
            n.iniciar()
            self.addCleanup(n.detener)

        self.raiz = TemporizadorFisico()
        self.app = ModoBotones(self.raiz)
        self.resultados_puerta = []
        reportar = self.app.hardware.al_resultado_puerta

        def registrar(resultado):
            self.resultados_puerta.append(resultado)
            reportar(resultado)
        self.app.hardware.al_resultado_puerta = registrar

        hilo = threading.Thread(target=self.raiz.mainloop, daemon=True)
        hilo.start()

        def cerrar():
            self.raiz.after(0, self.app.on_closing)
            hilo.join(3)
        self.addCleanup(cerrar)
        self.gpio = gpio_simulado.ESTADO
        self.antecamara = self.app.hardware.antecamara
        self.bocina = self.app.hardware.bocina
        time.sleep(0.3)

    # ------------------------------------------------------------ ayudas
    def pulsar(self, tecla):
        self.gpio.pulsar(self.gpio.pines_botones[tecla], 0.08)
        time.sleep(0.16)

    def intento(self, boton_puerta, identificador, clave, presencia=0.5):
        """Primer botón = puerta (Equipo 1), luego identificador y clave."""
        if presencia:
            self.gpio.presencia(presencia)
        time.sleep(0.15)
        for d in boton_puerta + identificador + clave:
            self.pulsar(d)

    def esperar(self, condicion, segundos=6.0):
        limite = time.time() + segundos
        while time.time() < limite:
            if condicion():
                return True
            time.sleep(0.02)
        return False

    def en_reposo(self):
        self.assertTrue(self.esperar(lambda: not self.app._en_resultado
                                     and self.app._captura_metodo is None, 8))
        time.sleep(0.2)

    def servo(self, puerta):
        return self.gpio.servo_pos.get(SERVO[puerta])

    def estado(self, puerta):
        return self.antecamara.puertas[puerta.lower()].estado

    def filas(self):
        return [(r["door"], r["nodo"], r["accessMethod"], r["result"])
                for r in reversed(self.servidor.central.bitacora())]

    def en_bitacora(self, fila):
        return self.esperar(lambda: fila in self.filas())

    # ------------------------------------------------------------ prueba
    def test_flujo_completo(self):
        central = self.servidor.central

        # A1. Arranque: el Equipo 1 lleva ambas puertas a 0°.
        self.assertEqual((self.servo("EXTERIOR"), self.servo("INTERIOR")),
                         (self.cerrada, self.cerrada))
        self.assertEqual((self.estado("EXTERIOR"), self.estado("INTERIOR")), ("CERRADA", "CERRADA"))

        # A9. Elegir puerta con el botón 3: error.wav y no cuenta como dígito.
        self.gpio.presencia(0.5)
        time.sleep(0.15)
        self.pulsar("3")
        self.assertTrue(self.esperar(lambda: "error" in self.bocina.historial, 1))
        self.assertIsNone(self.app._captura_metodo)

        # Captura cancelada: LED rojo del nodo aunque el supervisor del Equipo 1
        # reescriba los LEDs cada 0.02 s (salidas compartidas) + error.wav.
        self.bocina.historial.clear()
        self.pulsar("1")
        self.assertEqual(self.app._captura_metodo, "botones")
        self.assertTrue(self.esperar(lambda: self.gpio.nivel(LED_ROJO) == 1, 2))
        time.sleep(0.25)
        self.assertEqual(self.gpio.nivel(LED_ROJO), 1)
        self.assertIn("error", self.bocina.historial)
        self.en_reposo()
        self.assertTrue(self.esperar(lambda: self.gpio.nivel(LED_ROJO) == 0, 2))

        # A2. Exterior autorizada: exito.wav, LED verde, servo 1 a 140°, solo el servo 1.
        self.intento("1", "1111", "123123")
        self.assertTrue(self.esperar(lambda: self.servo("EXTERIOR") == self.abierta))
        self.assertEqual(self.servo("INTERIOR"), self.cerrada)
        self.assertIn("exito", self.bocina.historial)
        self.assertEqual(self.gpio.nivel(LED_VERDE), 1)
        self.assertTrue(self.en_bitacora(("EXTERIOR", "nodo-exterior", "buttons", "authorized")))
        self.assertTrue(self.en_bitacora(("EXTERIOR", "nodo-exterior", "buttons", "door opened")))
        self.en_reposo()
        # B3. Sin cruce no cierra (ya pasó la pantalla de resultado de 4 s).
        self.assertEqual(self.estado("EXTERIOR"), "ABIERTA")

        # B1. Interbloqueo: con la exterior abierta, la interior autorizada no abre.
        #     (TIEMPO_PASO largo: la presencia para usar los botones es también
        #     el cruce de la exterior, que así tarda en cerrarse.)
        with patch.object(self.e1.config, "TIEMPO_PASO", 60):
            self.intento("2", "1111", "123123")
            self.assertTrue(self.en_bitacora(
                ("INTERIOR", "nodo-interior", "buttons", "interlock blocked")))
            self.assertEqual(self.servo("INTERIOR"), self.cerrada)
            self.assertEqual(self.resultados_puerta[-1], "bloqueada_interbloqueo")
            self.en_reposo()
        # A3. El cruce ya se detectó: la exterior regresa a 0° tras TIEMPO_PASO.
        self.assertTrue(self.esperar(lambda: self.servo("EXTERIOR") == self.cerrada))
        self.assertTrue(self.esperar(lambda: self.gpio.nivel(LED_VERDE) == 0, 1))

        # B6. Interior con la antecámara vacía al abrir: BLOQUEADO_SIN_PRESENCIA.
        #     Sin la memoria de presencia (10 s, ver PruebaMemoriaPresencia): el
        #     PIR de 0.3 s para usar los botones ya bajó al abrir.
        with patch.object(self.app.hardware._hw_antecamara, "memoria_presencia_s", 0.0):
            self.intento("2", "1111", "123123", presencia=0.3)
            self.assertTrue(self.en_bitacora(
                ("INTERIOR", "nodo-interior", "buttons", "no presence")))
            self.assertEqual(self.servo("INTERIOR"), self.cerrada)
            self.en_reposo()

        # Rechazo del servidor (1121 sin permiso): el Equipo 1 no mueve el servo.
        self.intento("2", "1121", "321321")
        self.assertTrue(self.en_bitacora(("INTERIOR", "nodo-interior", "buttons", "no permission")))
        self.assertEqual(self.servo("INTERIOR"), self.cerrada)
        self.en_reposo()

        # A4/A5. Interior con alguien en la antecámara: abre y cierra cuando el PIR baja.
        self.gpio.pir_fijo(True)
        self.intento("2", "1111", "123123", presencia=0)
        self.assertTrue(self.esperar(lambda: self.servo("INTERIOR") == self.abierta))
        self.assertEqual(self.servo("EXTERIOR"), self.cerrada)
        self.assertTrue(self.en_bitacora(("INTERIOR", "nodo-interior", "buttons", "door opened")))
        self.en_reposo()
        self.assertEqual(self.estado("INTERIOR"), "ABIERTA")
        self.gpio.pir_fijo(False)
        self.assertTrue(self.esperar(lambda: self.servo("INTERIOR") == self.cerrada))

        # C1/C3/C5. Alarma por ambas abiertas: no abre nada hasta 'reset'.
        self.en_reposo()
        self.intento("1", "1111", "123123")
        self.assertTrue(self.esperar(lambda: self.servo("EXTERIOR") == self.abierta))
        self.en_reposo()
        consola.ejecutar("forzar int")
        self.assertTrue(self.esperar(lambda: self.antecamara.alarma is not None, 1))
        self.assertTrue(self.esperar(lambda: "fallo" in self.bocina.historial, 1))
        self.intento("1", "1111", "123123")
        self.assertTrue(self.esperar(lambda: "bloqueada_alarma" in self.resultados_puerta))
        # El Equipo 3 agregó "alarm active" a su lista cerrada (6 dic).
        self.assertTrue(self.en_bitacora(("EXTERIOR", "nodo-exterior", "buttons",
                                          "alarm active")))
        self.en_reposo()
        self.assertIn("operación normal", consola.ejecutar("reset"))
        self.assertIsNone(self.antecamara.alarma)
        self.assertEqual((self.servo("EXTERIOR"), self.servo("INTERIOR")),
                         (self.cerrada, self.cerrada))

        # Orden de la app para la INTERIOR con alguien en la antecámara: la
        # Raspberry selecciona esa puerta y el Equipo 1 la abre.
        time.sleep(0.2)                    # el PIR se ve en reposo (se arma)
        self.gpio.pir_fijo(True)
        # Presencia para la app (Equipo 4, C3): cada nodo la reporta al servidor
        # con su token; con un solo PIR, las dos puertas ven lo mismo.
        self.assertTrue(self.esperar(lambda: central.hay_presencia("INTERIOR")
                                     and central.hay_presencia("EXTERIOR")))
        time.sleep(0.2)
        decision = central.orden_movil("1111", "INTERIOR")
        self.assertTrue(self.esperar(
            lambda: central.respuestas_comandos.get(decision["commandId"]) == "door opened"))
        self.assertEqual(self.app.hardware.puerta_activa, "INTERIOR")
        self.assertEqual(self.servo("INTERIOR"), self.abierta)
        # El resultado físico llega en el ack a la fila de esa solicitud (la app
        # lo lee con GET /access/mobile/{requestId}) y no se duplica como evento.
        self.assertEqual(central.estado_movil(decision["requestId"])["result"], "door opened")
        self.en_reposo()
        time.sleep(0.6)                    # más que el intervalo de sincronización
        self.assertEqual([f for f in self.filas() if f[2] == "mobile"],
                         [("INTERIOR", "app-movil", "mobile", "door opened")])
        self.gpio.pir_fijo(False)
        self.assertTrue(self.esperar(lambda: self.servo("INTERIOR") == self.cerrada))

        # Una orden que esperó más que su vigencia (el Equipo 3 la vence a los
        # 30 s) no abre: se confirma como "opening failed".
        import access_flow
        self.en_reposo()
        with patch.object(access_flow, "VIGENCIA_COMANDO_S", -1.0):
            vencida = central.orden_movil("1111", "EXTERIOR")
            self.assertTrue(self.esperar(lambda: central.respuestas_comandos.get(
                vencida["commandId"]) == "opening failed"))
        self.assertEqual(self.servo("EXTERIOR"), self.cerrada)

        # Servidor caído: la interior no abre (política "denegar"); la exterior
        # sí, con la caché; al volver el servidor se sincroniza sin duplicados.
        central.caido_hasta = time.time() + 60
        self.gpio.pir_fijo(True)
        time.sleep(0.2)
        self.intento("2", "1111", "123123", presencia=0)
        self.assertTrue(self.esperar(lambda: self.nodos["INTERIOR"].en_linea is False))
        time.sleep(0.5)
        self.assertEqual(self.servo("INTERIOR"), self.cerrada)
        self.en_reposo()
        self.gpio.pir_fijo(False)
        time.sleep(0.2)
        self.intento("1", "1111", "123123")
        self.assertTrue(self.esperar(lambda: self.servo("EXTERIOR") == self.abierta))
        self.assertTrue(self.nodos["EXTERIOR"].almacen.pendientes() > 0)
        central.caido_hasta = 0
        self.assertTrue(self.esperar(
            lambda: all(n.almacen.pendientes() == 0 for n in self.nodos.values()), 10))

        # Ningún 403: cada puerta usó siempre el token de su propio nodo.
        self.assertTrue(all(n.almacen.rechazados() == [] for n in self.nodos.values()))


if __name__ == "__main__":
    unittest.main()
