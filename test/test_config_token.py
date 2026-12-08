"""El token del servidor real puede venir de un archivo fuera de git
(config: servidor.token_archivo; lo escribe despliegue/configurar_servidor.sh)."""
import tempfile
import unittest
from pathlib import Path

from nodo import config as config_mod


class PruebaTokenEnArchivo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "config").mkdir()
        (self.tmp / "certs").mkdir()

    def toml(self, extra):
        ruta = self.tmp / "config" / "nodo.toml"
        ruta.write_text('[nodo]\nid = "nodo-exterior"\npuerta = "EXTERIOR"\n'
                        '[servidor]\nurl = "https://10.0.0.5:8443"\n' + extra, encoding="utf-8")
        return ruta

    def test_lee_el_token_del_archivo_relativo_a_la_raiz(self):
        (self.tmp / "certs" / "token-exterior.txt").write_text("abc123\n", encoding="utf-8")
        c = config_mod.cargar(self.toml('token_archivo = "certs/token-exterior.txt"\n'))
        self.assertEqual(c.servidor.token, "abc123")

    def test_el_token_escrito_en_el_toml_gana(self):
        (self.tmp / "certs" / "token-exterior.txt").write_text("del-archivo", encoding="utf-8")
        c = config_mod.cargar(self.toml('token = "directo"\ntoken_archivo = "certs/token-exterior.txt"\n'))
        self.assertEqual(c.servidor.token, "directo")

    def test_archivo_inexistente_deja_el_token_vacio(self):
        # Copia recién clonada: la configuración carga y el nodo avisa al arrancar.
        c = config_mod.cargar(self.toml('token_archivo = "certs/no-existe.txt"\n'))
        self.assertEqual(c.servidor.token, "")

    def test_configuracion_del_repositorio_carga_sin_tokens(self):
        raiz = Path(__file__).resolve().parent.parent
        sistema = config_mod.cargar_sistema(raiz / "config" / "raspberry-unica.toml")
        for nodo in sistema.nodos:
            self.assertEqual(nodo.servidor.url, "https://127.0.0.1:8443")
            self.assertTrue(nodo.servidor.token_archivo.endswith(
                f"token-{nodo.nodo.puerta.lower()}.txt"))


if __name__ == "__main__":
    unittest.main()
