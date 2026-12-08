"""Lo que pidió el Equipo 4 (app) y ya implementó el Equipo 3 (5 dic):

- 2.2: el resultado físico de una orden de la app llega de inmediato en el ack
  (con su requestId); solo si el ack falla se manda como evento.
- 2.3: cada nodo reporta la presencia del PIR para su puerta
  (POST /api/v1/nodes/{nodeId}/presence; el servidor la vence a los 5 s).

Se prueba contra el servidor simulado, que sigue el código del Equipo 3
(server/api.py, node_commands.py, presence.py).
"""
import json
import threading
import time
import unittest
import urllib.error
import urllib.request

from nodo import servicio
from nodo.cliente_central import ClienteCentral, ErrorCredencial, ErrorSolicitud
from servidor_simulado.servidor import crear_servidor
from test_nodo_servicio import ConServidor, configuracion


class ConServidorConToken(ConServidor):
    def setUp(self):
        self.servidor = crear_servidor("127.0.0.1", 0, exigir_token=True)
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)
        self.addCleanup(servicio.establecer_fuente_presencia, None)

    def nodo(self, puerta="EXTERIOR", **extra):
        extra.setdefault("servidor", {})["token"] = f"token-demo-{puerta.lower()}"
        return super().nodo(puerta, **extra)

    def cliente(self, puerta):
        c = configuracion(self.url, puerta, servidor={"token": f"token-demo-{puerta.lower()}"})
        return ClienteCentral(c.servidor, c.nodo.id)

    def esperar(self, condicion, segundos=3.0):
        limite = time.time() + segundos
        while time.time() < limite:
            if condicion():
                return True
            time.sleep(0.02)
        return False


class PruebaPresencia(ConServidorConToken):
    def test_cada_nodo_reporta_el_pir_de_su_puerta(self):
        pir = {"valor": False}
        servicio.establecer_fuente_presencia(lambda: pir["valor"])
        nodos = [self.nodo(p, presencia={"intervalo_s": 0.3}) for p in ("EXTERIOR", "INTERIOR")]
        for n in nodos:
            n.iniciar()
        central = self.servidor.central
        self.assertTrue(self.esperar(lambda: all(p in central.presencia
                                                 for p in ("EXTERIOR", "INTERIOR"))))
        self.assertFalse(central.hay_presencia("EXTERIOR"))
        pir["valor"] = True                       # un cambio se manda de inmediato
        self.assertTrue(self.esperar(lambda: central.hay_presencia("EXTERIOR")
                                     and central.hay_presencia("INTERIOR"), 1.0))
        pir["valor"] = False
        self.assertTrue(self.esperar(lambda: not central.hay_presencia("INTERIOR"), 1.0))

    def test_se_repite_antes_de_que_el_servidor_la_venza(self):
        servicio.establecer_fuente_presencia(lambda: True)
        n = self.nodo("INTERIOR", presencia={"intervalo_s": 0.2})
        n.iniciar()
        central = self.servidor.central
        self.assertTrue(self.esperar(lambda: "INTERIOR" in central.presencia))
        primera = central.presencia["INTERIOR"][1]
        self.assertTrue(self.esperar(lambda: central.presencia["INTERIOR"][1] > primera, 1.0))

    def test_sin_dato_del_pir_no_se_reporta(self):
        servicio.establecer_fuente_presencia(lambda: None)   # PIR estabilizándose
        n = self.nodo("EXTERIOR", presencia={"intervalo_s": 0.2})
        n.iniciar()
        time.sleep(0.6)
        self.assertNotIn("EXTERIOR", self.servidor.central.presencia)

    def test_servidor_caido_no_rompe_y_se_reporta_al_volver(self):
        servicio.establecer_fuente_presencia(lambda: True)
        self.caer(60)
        n = self.nodo("EXTERIOR", presencia={"intervalo_s": 0.2})
        n.iniciar()
        time.sleep(0.5)
        self.assertNotIn("EXTERIOR", self.servidor.central.presencia)
        self.levantar()
        self.assertTrue(self.esperar(lambda: self.servidor.central.hay_presencia("EXTERIOR")))

    def test_un_nodo_no_puede_reportar_la_otra_puerta(self):
        with self.assertRaises(ErrorCredencial):
            self.cliente("EXTERIOR")._solicitar(
                "POST", "/api/v1/nodes/nodo-exterior/presence",
                {"door": "INTERIOR", "present": True})

    def test_desactivado_o_api_guia_no_reporta(self):
        servicio.establecer_fuente_presencia(lambda: True)
        n = self.nodo("EXTERIOR", presencia={"reportar": False})
        n.iniciar()
        time.sleep(0.4)
        self.assertNotIn("EXTERIOR", self.servidor.central.presencia)
        self.assertNotIn("nodo-presencia", [h.name for h in n._hilos])


class PruebaResultadoDeLaApp(ConServidorConToken):
    def orden(self, puerta="INTERIOR"):
        central = self.servidor.central
        decision = central.orden_movil("1111", puerta)
        comandos = central.esperar_comandos(central.nodos[puerta], 0)
        return decision, comandos[0]

    def test_el_ack_deja_el_resultado_fisico_en_la_fila_de_la_solicitud(self):
        decision, comando = self.orden()
        n = self.nodo("INTERIOR")
        self.assertTrue(n.confirmar_comando(comando["commandId"], "abierta"))
        central = self.servidor.central
        self.assertEqual(central.estado_movil(decision["requestId"])["result"], "door opened")
        self.assertEqual(n.almacen.pendientes(), 0)
        self.assertEqual([r["result"] for r in central.bitacora()], ["door opened"])

    def test_cada_resultado_fisico_es_un_outcome_valido(self):
        n = self.nodo("INTERIOR")
        for interno, central_ in (("abierta", "door opened"),
                                  ("bloqueada_interbloqueo", "interlock blocked"),
                                  ("bloqueada_alarma", "alarm active"),
                                  ("sin_presencia", "no presence"),
                                  ("falla_apertura", "opening failed")):
            with self.subTest(interno=interno):
                decision, comando = self.orden()
                self.assertTrue(n.confirmar_comando(comando["commandId"], interno))
                self.assertEqual(self.servidor.central.estado_movil(
                    decision["requestId"])["result"], central_)

    def test_ack_fallido_devuelve_false(self):
        _, comando = self.orden()
        n = self.nodo("INTERIOR")
        self.caer(60)
        self.assertFalse(n.confirmar_comando(comando["commandId"], "abierta"))
        self.levantar()
        self.assertFalse(n.confirmar_comando("no-existe", "abierta"))    # 404

    def test_outcome_fuera_de_la_lista_es_400_como_en_el_equipo_3(self):
        _, comando = self.orden()
        with self.assertRaises(ErrorSolicitud):
            self.cliente("INTERIOR").confirmar_comando(comando["commandId"], "authorized")


class PruebaRutasDeLaApp(ConServidorConToken):
    """Las rutas que usa la app en el simulado responden como las del Equipo 3."""

    def pedir(self, metodo, ruta, cuerpo=None):
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(self.url + ruta, data=datos, method=metodo,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_login_acceso_estado_y_presencia(self):
        estado, sesion = self.pedir("POST", "/auth/login", {"identifier": "1111"})
        self.assertEqual(estado, 200)
        self.assertEqual(self.pedir("GET", "/presence?door=INTERIOR"),
                         (200, {"door": "INTERIOR", "present": False}))
        self.assertEqual(self.pedir("GET", "/presence?door=X")[0], 422)
        rid = "0b8f9c1e-7a52-4d0e-9c43-1d2f3a4b5c6d"
        estado, r = self.pedir("POST", "/access/mobile", {
            "sessionToken": sesion["sessionToken"], "door": "INTERIOR", "requestId": rid})
        self.assertEqual((estado, r["result"], r["requestId"]), (200, "authorized", rid))
        self.assertEqual(self.pedir("GET", f"/access/mobile/{rid}")[1]["result"], "authorized")
        self.assertEqual(self.pedir("POST", "/access/mobile", {
            "sessionToken": "vencida", "door": "INTERIOR", "requestId": rid})[0], 401)
        self.assertEqual(self.pedir("GET", "/access/mobile/desconocido")[0], 404)


if __name__ == "__main__":
    unittest.main()
