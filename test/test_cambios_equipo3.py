"""Si el servidor del Equipo 3 responde distinto a lo acordado, el nodo no se rompe.

Cada caso simula un cambio posible en su backend (valores con otro nombre,
campos de más o de menos, códigos HTTP distintos, rutas movidas). Lo que se
exige siempre:

- el nodo NUNCA abre por una respuesta que no entiende;
- no lanza excepciones hacia el programa (la capa del Equipo 1 sigue operando);
- no se pierde ningún evento: queda en la bandeja o apartado para revisión.

Si un cambio del Equipo 3 hace fallar algo aquí, el arreglo va en
src/nodo/cliente_central.py o src/nodo/vocabulario.py, nunca en equipo1/.
"""
import json
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nodo.almacen import Almacen
from nodo.servicio import NodoAcceso, ahora_utc
from test_nodo_servicio import ConServidor, configuracion


class ServidorCambiante:
    """Servidor mínimo cuyas respuestas se cambian en cada prueba."""

    def __init__(self):
        self.respuestas = {}          # ruta -> (estado, cuerpo str | dict | callable)
        dueno = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _responder(self):
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = json.loads(self.rfile.read(largo) or b"{}") if largo else {}
                estado, respuesta = dueno.respuestas.get(self.path.split("?")[0],
                                                         (404, {"detail": "Not Found"}))
                if callable(respuesta):
                    respuesta = respuesta(cuerpo)
                datos = respuesta if isinstance(respuesta, str) else json.dumps(respuesta)
                self.send_response(estado)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(datos.encode())

            do_GET = do_POST = _responder

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def cerrar(self):
        self.http.shutdown()
        self.http.server_close()


class PruebaCambiosDelServidor(unittest.TestCase):
    def setUp(self):
        self.srv = ServidorCambiante()
        self.addCleanup(self.srv.cerrar)

    def nodo(self, puerta="INTERIOR"):
        # INTERIOR: política 'denegar', así ninguna caché puede abrir por accidente.
        n = NodoAcceso(configuracion(self.srv.url, puerta,
                                     sin_conexion={"politica": "denegar"}),
                       almacen=Almacen(":memory:"))
        self.addCleanup(n.detener)
        return n

    def solicitud(self, estado, cuerpo):
        self.srv.respuestas["/api/v1/access-requests"] = (estado, cuerpo)

    def decidir(self, n):
        return n.decidir("botones", "1111", permiso_rol_local=True)

    # ------------------------------------------------ respuesta a la solicitud
    def test_lo_acordado_autoriza(self):
        self.solicitud(200, lambda c: {"requestId": c["requestId"], "result": "authorized",
                                       "userId": 7})
        self.assertEqual(self.decidir(self.nodo()), "autorizado")

    def test_resultado_con_otro_nombre_no_abre(self):
        n = self.nodo()
        for valor in ("Authorized", "AUTHORIZED", "granted", "allowed", "ok", "true", ""):
            with self.subTest(result=valor):
                self.solicitud(200, {"result": valor})
                self.assertNotEqual(self.decidir(n), "autorizado")

    def test_result_que_no_es_texto_no_abre(self):
        n = self.nodo()
        for valor in (True, 1, None, ["authorized"], {"value": "authorized"}):
            with self.subTest(result=valor):
                self.solicitud(200, {"result": valor})
                self.assertNotEqual(self.decidir(n), "autorizado")

    def test_campos_de_mas_o_userid_con_otro_tipo_no_estorban(self):
        n = self.nodo()
        for extra in ({}, {"userId": "7"}, {"userId": None}, {"message": "ok", "door": "INTERIOR",
                                                              "timestamp": ahora_utc()}):
            with self.subTest(extra=extra):
                self.solicitud(200, {"result": "authorized", **extra})
                self.assertEqual(self.decidir(n), "autorizado")

    def test_errores_http_y_respuestas_ilegibles_no_abren_ni_rompen(self):
        n = self.nodo()
        casos = [(500, {"detail": "error"}), (503, {"detail": "db"}), (502, "<html>proxy</html>"),
                 (200, "<html>no es json</html>"), (200, ""), (200, "[]"),
                 (400, {"detail": "bad"}), (401, {"detail": "token"}), (403, {"detail": "door"}),
                 (404, {"detail": "Not Found"}), (422, {"detail": [{"loc": ["body", "door"]}]})]
        for estado, cuerpo in casos:
            with self.subTest(estado=estado, cuerpo=cuerpo):
                antes = n.almacen.pendientes()
                self.solicitud(estado, cuerpo)
                self.assertEqual(self.decidir(n), "error_sistema")
                # El intento queda en la bandeja para la bitácora.
                self.assertEqual(n.almacen.pendientes(), antes + 1)

    def test_ruta_movida_no_abre(self):
        # El Equipo 3 cambia la ruta (p. ej. sin /api/v1): todo responde 404.
        self.srv.respuestas.clear()
        self.assertEqual(self.decidir(self.nodo()), "error_sistema")

    # ------------------------------------------------------ sincronización
    def evento(self, n):
        n._encolar(str(uuid.uuid4()), ahora_utc(), "buttons", "door opened", None)
        return n.almacen.pendientes()

    def sync(self, estado, cuerpo):
        self.srv.respuestas["/api/v1/events/sync"] = (estado, cuerpo)

    def test_sincronizacion_con_respuesta_distinta_conserva_los_eventos(self):
        n = self.nodo()
        pendientes = self.evento(n)
        for estado, cuerpo in ((200, {"status": "ok"}), (200, {"confirmed": "todos"}),
                               (200, "<html/>"), (500, {"detail": "x"}), (404, {"detail": "x"})):
            with self.subTest(estado=estado, cuerpo=cuerpo):
                self.sync(estado, cuerpo)
                n.almacen.reanudar()
                n.sincronizar_una_vez()
                total = n.almacen.pendientes() + len(n.almacen.rechazados())
                self.assertEqual(total, pendientes, "no se debe perder ningún evento")

    def test_sincronizacion_sin_lista_failed_y_ids_en_mayusculas(self):
        n = self.nodo()
        self.evento(n)
        self.sync(200, lambda c: {"confirmed": [e["eventId"].upper() for e in c["events"]]})
        n.sincronizar_una_vez()
        self.assertEqual(n.almacen.pendientes(), 0)


class PruebaBandejaAlVolverElServidor(ConServidor):
    def test_al_volver_el_servidor_se_manda_toda_la_bandeja(self):
        n = self.nodo("INTERIOR")
        n.decidir("botones", "1111")
        self.caer(60)
        n.decidir("botones", "1111")
        n.reportar_puerta("abierta", "botones", "1111")
        n.sincronizar_una_vez()          # falla: quedan pospuestos con reintento escalonado
        self.assertEqual(n.almacen.tomar_lote(50), [])
        self.levantar()
        n.decidir("botones", "1111")     # primer contacto después de la caída
        self.assertEqual(n.sincronizar_una_vez()["confirmados"], 2)
        self.assertEqual(n.almacen.pendientes(), 0)


if __name__ == "__main__":
    unittest.main()
