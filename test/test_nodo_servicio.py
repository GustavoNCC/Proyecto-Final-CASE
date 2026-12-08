"""Pruebas del núcleo del nodo contra el servidor central simulado (HTTP real
en un puerto local), incluida la caída del servidor y la sincronización."""
import json
import re
import threading
import time
import unittest
import uuid
from pathlib import Path

from nodo import config as config_mod
from nodo.almacen import Almacen
from nodo.cliente_central import ClienteCentral, ServidorNoDisponible
from nodo.servicio import NodoAcceso, ahora_utc
from servidor_simulado.servidor import crear_servidor


def configuracion(url, puerta="EXTERIOR", **extra):
    c = config_mod.ConfigNodo()
    c.nodo.id = "nodo-" + puerta.lower()
    c.nodo.puerta = puerta
    c.servidor.url = url
    c.servidor.tiempo_espera_s = 0.5
    c.sincronizacion.intervalo_s = 0.05
    for seccion, valores in extra.items():
        for k, v in valores.items():
            setattr(getattr(c, seccion), k, v)
    return config_mod.validar(c)


class ConServidor(unittest.TestCase):
    def setUp(self):
        self.servidor = crear_servidor("127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

    def nodo(self, puerta="EXTERIOR", **extra):
        n = NodoAcceso(configuracion(self.url, puerta, **extra), almacen=Almacen(":memory:"))
        self.addCleanup(n.detener)
        return n

    def caer(self, segundos):
        self.servidor.central.caido_hasta = time.time() + segundos

    def levantar(self):
        self.servidor.central.caido_hasta = 0


class PruebaDecisionEnLinea(ConServidor):
    def test_resultados_del_servidor_en_vocabulario_interno(self):
        n = self.nodo("INTERIOR")
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(n.decidir("facial", "1113"), "sin_permiso")     # solo EXTERIOR
        self.assertEqual(n.decidir("interfaz_grafica", "9999"), "no_reconocido")
        self.assertEqual(n.decidir("facial", None), "no_reconocido")
        self.assertEqual(n.decidir("app_movil", "1122"), "sin_permiso")  # inactivo
        self.assertTrue(n.en_linea)
        self.assertEqual(n.almacen.pendientes(), 0)  # el servidor ya los registró

    def test_el_servidor_registra_cada_intento_con_metodo_del_equipo_3(self):
        n = self.nodo()
        n.decidir("botones", "1111")
        n.decidir("interfaz_grafica", "1121")
        bitacora = self.servidor.central.bitacora()
        self.assertEqual({(r["accessMethod"], r["result"]) for r in bitacora},
                         {("buttons", "authorized"), ("GUI", "no permission")})
        self.assertTrue(all(r["nodo"] == "nodo-exterior" for r in bitacora))

    def test_guarda_la_decision_y_el_user_id_central(self):
        n = self.nodo()
        n.decidir("botones", "1113")
        guardada = n.almacen.decision_guardada("1113", "EXTERIOR", 60)
        self.assertEqual(guardada["result"], "authorized")
        self.assertEqual(guardada["userId"], 3)


class PruebaSinConexion(ConServidor):
    def test_usa_la_ultima_decision_guardada(self):
        n = self.nodo()
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(n.decidir("botones", "1121"), "sin_permiso")
        self.caer(60)
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(n.decidir("botones", "1121"), "sin_permiso")
        self.assertFalse(n.en_linea)
        self.assertEqual(n.almacen.pendientes(), 2)

    def test_sin_cache_usa_el_permiso_del_rol_local(self):
        n = self.nodo()
        self.caer(60)
        self.assertEqual(n.decidir("botones", "1112", permiso_rol_local=True), "autorizado")
        self.assertEqual(n.decidir("botones", "1112", permiso_rol_local=False), "sin_permiso")
        self.assertEqual(n.decidir("botones", "1112"), "error_sistema")  # sin dato local

    def test_politica_denegar_nunca_abre_sin_servidor(self):
        n = self.nodo("INTERIOR", sin_conexion={"politica": "denegar"})
        n.decidir("botones", "1111")
        self.caer(60)
        self.assertEqual(n.decidir("botones", "1111", permiso_rol_local=True), "error_sistema")

    def test_cache_vencida_no_se_usa(self):
        n = self.nodo(sin_conexion={"vigencia_cache_horas": 0.0, "usar_permiso_rol_local": False})
        n.decidir("botones", "1111")
        self.caer(60)
        self.assertEqual(n.decidir("botones", "1111"), "error_sistema")

    def test_responde_dentro_del_tiempo_de_espera(self):
        n = NodoAcceso(configuracion("http://10.255.255.1:9"), almacen=Almacen(":memory:"))
        inicio = time.monotonic()
        self.assertEqual(n.decidir("botones", "1111", permiso_rol_local=True), "autorizado")
        self.assertLess(time.monotonic() - inicio, 1.5)


class PruebaSincronizacion(ConServidor):
    def test_eventos_sin_conexion_llegan_al_servidor_una_sola_vez(self):
        n = self.nodo()
        n.decidir("botones", "1111")
        self.caer(60)
        n.decidir("botones", "1111")
        n.decidir("facial", None)
        n.reportar_puerta("abierta", "botones", "1111")
        self.assertEqual(n.almacen.pendientes(), 3)
        self.assertEqual(n.sincronizar_una_vez()["confirmados"], 0)   # sigue caído
        self.assertEqual(n.almacen.pendientes(), 3)

        self.levantar()
        n.almacen._conexion.execute("UPDATE eventos_pendientes SET proximo_intento = 0")
        self.assertEqual(n.sincronizar_una_vez()["confirmados"], 3)
        self.assertEqual(n.almacen.pendientes(), 0)
        sincronizados = [r for r in self.servidor.central.bitacora() if r["origen"] == "sincronizado"]
        self.assertEqual(len(sincronizados), 3)
        self.assertIn("door opened", {r["result"] for r in sincronizados})
        self.assertIn("not recognized", {r["result"] for r in sincronizados})

    def test_reenviar_el_mismo_evento_no_duplica(self):
        n = self.nodo()
        evento = {"eventId": str(uuid.uuid4()), "userId": 1, "door": "EXTERIOR",
                  "occurredAt": ahora_utc(), "accessMethod": "buttons", "result": "authorized"}
        cliente = ClienteCentral(n.config.servidor, "nodo-exterior")
        self.assertEqual(cliente.sincronizar([evento])["confirmed"], [evento["eventId"]])
        self.assertEqual(cliente.sincronizar([evento])["confirmed"], [evento["eventId"]])
        self.assertEqual(sum(r["eventId"] == evento["eventId"]
                             for r in self.servidor.central.bitacora()), 1)

    def test_conflicto_se_aparta_y_no_bloquea_a_los_demas(self):
        n = self.nodo()
        repetido = str(uuid.uuid4())
        base = {"userId": 1, "door": "EXTERIOR", "occurredAt": ahora_utc(),
                "accessMethod": "buttons", "result": "authorized"}
        ClienteCentral(n.config.servidor, "x").sincronizar([{"eventId": repetido, **base}])
        n.almacen.encolar({"eventId": repetido, **base, "result": "no permission"})
        n.almacen.encolar({"eventId": str(uuid.uuid4()), **base})
        resumen = n.sincronizar_una_vez()
        self.assertEqual((resumen["confirmados"], resumen["rechazados"]), (1, 1))
        self.assertEqual(n.almacen.pendientes(), 0)
        self.assertEqual(n.almacen.rechazados()[0]["code"], "EVENT_ID_CONFLICT")

    def test_evento_invalido_se_aparta_uno_por_uno(self):
        n = self.nodo()
        n.almacen.encolar({"eventId": str(uuid.uuid4()), "userId": None, "door": "EXTERIOR",
                           "occurredAt": "ayer", "accessMethod": "buttons",
                           "result": "not recognized"})
        n.almacen.encolar({"eventId": str(uuid.uuid4()), "userId": None, "door": "EXTERIOR",
                           "occurredAt": ahora_utc(), "accessMethod": "buttons",
                           "result": "not recognized"})
        resumen = n.sincronizar_una_vez()
        self.assertEqual((resumen["confirmados"], resumen["rechazados"]), (1, 1))

    def test_hilo_sincroniza_solo_al_volver_el_servidor(self):
        n = self.nodo()
        n.decidir("botones", "1111")
        self.caer(0.6)
        n.decidir("botones", "1111")
        n.config.sincronizacion.reintento_maximo_s = 0.2
        n.iniciar()
        limite = time.time() + 5
        while n.almacen.pendientes() and time.time() < limite:
            time.sleep(0.05)
        self.assertEqual(n.almacen.pendientes(), 0)
        self.assertTrue(n.en_linea)

    def test_formato_de_hora_del_equipo_3(self):
        self.assertRegex(ahora_utc(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")


class PruebaContratoEquipo3(ConServidor):
    """Lo que el Equipo 3 aceptó en su respuesta del 4 dic 2026."""

    def test_listas_cerradas_de_resultado_y_metodo(self):
        cliente = ClienteCentral(configuracion(self.url).servidor, "nodo-exterior")
        base = {"eventId": str(uuid.uuid4()), "userId": None, "door": "EXTERIOR",
                "occurredAt": ahora_utc(), "accessMethod": "buttons"}
        for resultado in ("authorized", "no permission", "not recognized", "system error",
                          "door opened", "interlock blocked", "opening failed", "no presence",
                          "alarm active"):
            evento = {**base, "eventId": str(uuid.uuid4()), "result": resultado}
            self.assertEqual(cliente.sincronizar([evento])["confirmed"], [evento["eventId"]])
        from nodo.cliente_central import ErrorSolicitud
        with self.assertRaises(ErrorSolicitud):
            cliente.sincronizar([{**base, "result": "abierta"}])
        with self.assertRaises(ErrorSolicitud):
            cliente.sincronizar([{**base, "accessMethod": "botones", "result": "authorized"}])

    def test_respuesta_tardia_se_confirma_en_vez_de_conflicto(self):
        n = self.nodo()
        request_id = str(uuid.uuid4())
        # El servidor sí registró la solicitud en línea...
        self.servidor.central.solicitud({"requestId": request_id, "door": "EXTERIOR",
                                         "accessMethod": "buttons", "identifier": "1121"},
                                        "nodo-exterior")
        # ...pero el nodo no recibió la respuesta y decidió sin conexión.
        n.almacen.encolar({"eventId": request_id, "userId": 4, "door": "EXTERIOR",
                           "occurredAt": ahora_utc(), "accessMethod": "buttons",
                           "result": "authorized"})
        resumen = n.sincronizar_una_vez()
        self.assertEqual((resumen["confirmados"], resumen["rechazados"]), (1, 0))
        filas = [r for r in self.servidor.central.bitacora() if r["eventId"] == request_id]
        self.assertEqual([r["result"] for r in filas], ["no permission"])  # vale la del servidor


class PruebaApiGuiaEquipo3(ConServidor):
    """POST /access/node de la Guía de Integración del Equipo 3 (api.py)."""

    def test_decide_con_access_node_y_guarda_eventos_sin_ruta_de_sincronizacion(self):
        n = self.nodo(servidor={"api": "guia"})
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(n.decidir("facial", "1121"), "sin_permiso")
        self.assertEqual(n.decidir("facial", None), "no_reconocido")
        self.assertTrue(n.cliente.salud())
        self.assertEqual(len(self.servidor.central.bitacora()), 3)
        n.reportar_puerta("abierta", "botones", "1111")
        self.assertEqual(n.sincronizar_una_vez()["enviados"], 0)
        self.assertEqual(n.almacen.pendientes(), 1)    # se conserva para cuando haya ruta

    def test_sin_conexion_funciona_igual(self):
        n = self.nodo(servidor={"api": "guia"})
        n.decidir("botones", "1111")
        self.caer(60)
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertIsNone(n.almacen.decision_guardada("1111", "EXTERIOR", 60)["userId"])

    def test_rutas_de_la_app_de_la_guia(self):
        central = self.servidor.central
        self.assertEqual(central.iniciar_sesion("9999")[0], 401)
        estado, cuerpo = central.iniciar_sesion("1113")
        self.assertEqual(estado, 200)
        self.assertEqual(central.acceso_movil({"sessionToken": cuerpo["sessionToken"],
                                               "door": "INTERIOR"})["result"], "no permission")

    def test_guia_sin_ordenes(self):
        c = configuracion(self.url)
        c.servidor.api = "guia"
        c.comandos.habilitado = True
        with self.assertRaises(config_mod.ErrorConfiguracion):
            config_mod.validar(c)


class PruebaCredencialDelNodo(unittest.TestCase):
    def setUp(self):
        self.servidor = crear_servidor("127.0.0.1", 0, exigir_token=True)
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

    def nodo(self, puerta, token):
        n = NodoAcceso(configuracion(self.url, puerta, servidor={"token": token}),
                       almacen=Almacen(":memory:"))
        self.addCleanup(n.detener)
        return n

    def test_token_correcto(self):
        n = self.nodo("EXTERIOR", "token-demo-exterior")
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(self.servidor.central.bitacora()[0]["nodo"], "nodo-exterior")

    def test_token_de_otra_puerta_no_abre_y_conserva_eventos(self):
        n = self.nodo("EXTERIOR", "token-demo-interior")   # credencial del nodo interior
        self.assertEqual(n.decidir("botones", "1111"), "error_sistema")
        self.assertEqual(self.servidor.central.bitacora(), [])
        n.sincronizar_una_vez()
        self.assertEqual(n.almacen.pendientes(), 1)       # no se descarta
        self.assertEqual(n.almacen.rechazados(), [])

    def test_token_invalido(self):
        n = self.nodo("INTERIOR", "otro")
        self.assertEqual(n.decidir("facial", "1111"), "error_sistema")
        self.assertEqual(n.almacen.pendientes(), 1)


class PruebaComandos(ConServidor):
    def test_orden_de_la_app_llega_al_nodo_de_esa_puerta(self):
        n = self.nodo("INTERIOR", comandos={"habilitado": True, "espera_larga_s": 2.0})
        n.iniciar()
        time.sleep(0.2)
        decision = self.servidor.central.orden_movil("1111", "INTERIOR")
        comando = n.comandos.get(timeout=3)
        self.assertEqual(comando["commandId"], decision["commandId"])
        self.assertEqual(comando["identifier"], "1111")
        n.confirmar_comando(comando["commandId"], "abierta")
        self.assertEqual(self.servidor.central.respuestas_comandos[comando["commandId"]],
                         "door opened")

    def test_orden_denegada_no_genera_comando(self):
        self.assertNotIn("commandId", self.servidor.central.orden_movil("1113", "INTERIOR"))


class PruebaConfiguracion(unittest.TestCase):
    def test_archivos_de_ejemplo_son_validos(self):
        for ruta in Path("config").glob("*.toml"):
            with self.subTest(ruta=ruta.name):
                s = config_mod.cargar_sistema(ruta)
                for c in s.nodos:
                    self.assertIn(c.nodo.puerta, ("EXTERIOR", "INTERIOR"))
        doble = config_mod.cargar_sistema("config/raspberry-unica.toml")
        self.assertTrue(doble.doble)
        self.assertEqual({n.nodo.puerta: n.pines.servo for n in doble.nodos},
                         {"EXTERIOR": 26, "INTERIOR": 13})
        self.assertEqual(doble.nodos[0].pines.boton_4, 22)   # dígito 4, no cambio de puerta
        self.assertFalse(hasattr(doble, "boton_cambio"))

    def test_rechaza_opciones_desconocidas_y_tipos_incorrectos(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write('[nodo]\npuerta = "LATERAL"\n')
        with self.assertRaises(config_mod.ErrorConfiguracion):
            config_mod.cargar(f.name)
        with open(f.name, "w") as g:
            g.write('[servidor]\ntiempo_espera = 2\n')
        with self.assertRaisesRegex(config_mod.ErrorConfiguracion, "desconocida"):
            config_mod.cargar(f.name)
        with open(f.name, "w") as g:
            g.write('[pines]\npir = "27"\n')
        with self.assertRaisesRegex(config_mod.ErrorConfiguracion, "int"):
            config_mod.cargar(f.name)


if __name__ == "__main__":
    unittest.main()
