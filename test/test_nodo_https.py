"""Escenario acordado con el Equipo 3: HTTPS, token por nodo y TLS mutuo.
Usa los certificados que genera despliegue/generar_certificados.sh."""
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from nodo import config as config_mod
from nodo.almacen import Almacen
from nodo.servicio import NodoAcceso
from servidor_simulado.servidor import crear_servidor

RAIZ = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("openssl"), "openssl no está instalado")
class PruebaHttpsTokenYTlsMutuo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        subprocess.run([str(RAIZ / "despliegue/generar_certificados.sh"), str(cls.dir)],
                       check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def levantar(self, mtls):
        c = self.dir
        servidor = crear_servidor("127.0.0.1", 0, cert=str(c / "servidor-central.pem"),
                                  key=str(c / "servidor-central.key"), exigir_token=True,
                                  ca_clientes=str(c / "ca.pem") if mtls else None)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        return servidor, f"https://localhost:{servidor.server_address[1]}"

    def nodo(self, url, token, cert=True, puerta="EXTERIOR"):
        cfg = config_mod.ConfigNodo()
        cfg.nodo.id, cfg.nodo.puerta = f"nodo-{puerta.lower()}", puerta
        s = cfg.servidor
        s.url, s.ca, s.token, s.tiempo_espera_s = url, str(self.dir / "ca.pem"), token, 1.0
        if cert:
            s.certificado_cliente = str(self.dir / f"nodo-{puerta.lower()}.pem")
            s.clave_cliente = str(self.dir / f"nodo-{puerta.lower()}.key")
        n = NodoAcceso(config_mod.validar(cfg), almacen=Almacen(":memory:"))
        self.addCleanup(n.detener)
        return n

    def test_https_con_token(self):
        servidor, url = self.levantar(mtls=False)
        n = self.nodo(url, "token-demo-exterior", cert=False)
        self.assertTrue(n.cliente.salud())
        self.assertEqual(n.decidir("botones", "1111"), "autorizado")
        self.assertEqual(servidor.central.bitacora()[0]["nodo"], "nodo-exterior")

    def test_tls_mutuo(self):
        servidor, url = self.levantar(mtls=True)
        self.assertEqual(self.nodo(url, "token-demo-interior", puerta="INTERIOR")
                         .decidir("facial", "1111"), "autorizado")
        # Sin certificado cliente el servidor corta la conexión: el nodo no
        # tiene servidor y aplica su política sin conexión.
        sin_cert = self.nodo(url, "token-demo-exterior", cert=False)
        self.assertEqual(sin_cert.decidir("botones", "1111"), "error_sistema")
        self.assertFalse(sin_cert.en_linea)

    def test_ca_equivocada_no_conecta(self):
        _, url = self.levantar(mtls=False)
        n = self.nodo(url, "token-demo-exterior", cert=False)
        n.cliente._contexto = __import__("ssl").create_default_context()  # CA del sistema
        self.assertEqual(n.decidir("botones", "1111"), "error_sistema")
        self.assertFalse(n.en_linea)

    def test_falta_el_archivo_de_la_ca(self):
        cfg = config_mod.ConfigNodo()
        cfg.servidor.url, cfg.servidor.ca = "https://servidor-central.local:8443", "/no/existe.pem"
        with self.assertRaisesRegex(ValueError, "generar_certificados"):
            NodoAcceso(config_mod.validar(cfg), almacen=Almacen(":memory:"))


if __name__ == "__main__":
    unittest.main()
