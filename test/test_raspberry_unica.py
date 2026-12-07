"""Una sola Raspberry para las dos puertas, con la capa física del Equipo 1."""
import sys
import tempfile
import types
import unittest
from pathlib import Path

from nodo import config as config_mod
from nodo import consola, equipo1
from nodo.vocabulario import RESULTADO_PUERTA_A_CENTRAL


class PruebaConfiguracion(unittest.TestCase):
    def sistema(self, **cambios):
        s = config_mod.cargar_sistema("config/raspberry-unica.toml")
        for clave, valor in cambios.items():
            if clave == "servo_interior":
                s.nodos[1].pines.servo = valor
            elif clave.startswith("pin_"):
                setattr(s.nodos[0].pines, clave[4:], valor)
            else:
                setattr(s, clave, valor)
        return config_mod.validar_sistema(s)

    def test_valida_y_por_omision(self):
        s = self.sistema()
        self.assertTrue(s.doble)
        self.assertEqual({n.nodo.puerta: n.pines.servo for n in s.nodos},
                         {"EXTERIOR": 26, "INTERIOR": 13})
        self.assertEqual(config_mod.RUTA_SISTEMA_POR_OMISION.name, "raspberry-unica.toml")

    def test_errores(self):
        for cambios in ({"servo_interior": 26}, {"puerta_inicial": "LATERAL"},
                        {"pin_boton_4": 14}):
            with self.subTest(cambios=cambios), self.assertRaises(config_mod.ErrorConfiguracion):
                self.sistema(**cambios)

    def test_pines_distintos_a_los_del_equipo_1(self):
        with self.assertRaisesRegex(config_mod.ErrorConfiguracion, "Equipo 1"):
            self.sistema(pin_pir=17)
        with self.assertRaisesRegex(config_mod.ErrorConfiguracion, "INTERIOR"):
            self.sistema(servo_interior=12)

    def test_opciones_retiradas_explican_el_cambio(self):
        carpeta = Path(tempfile.mkdtemp())
        for opcion, texto in (("boton_cambio = 22", "primer botón"),
                              ("tiempo_puerta_abierta_s = 3.0", "cruce")):
            (carpeta / "u.toml").write_text(
                f'[raspberry_unica]\nnodos = ["a.toml", "b.toml"]\n{opcion}\n')
            with self.subTest(opcion=opcion), \
                    self.assertRaisesRegex(config_mod.ErrorConfiguracion, texto):
                config_mod.cargar_sistema(carpeta / "u.toml")

    def test_carpeta_del_equipo_1_configurable(self):
        carpeta = Path(tempfile.mkdtemp())
        for nombre in ("nodo-exterior.toml", "nodo-interior.toml"):
            (carpeta / nombre).write_text(Path("config", nombre).read_text())
        (carpeta / "u.toml").write_text(
            '[raspberry_unica]\nnodos = ["nodo-exterior.toml", "nodo-interior.toml"]\n'
            'equipo1 = "no-existe"\n')
        with self.assertRaisesRegex(config_mod.ErrorConfiguracion, "faltan los módulos"):
            config_mod.cargar_sistema(carpeta / "u.toml")


class PruebaCargaEquipo1(unittest.TestCase):
    def test_no_reemplaza_los_modulos_del_nodo(self):
        propios = {n: types.ModuleType(n) for n in ("hardware", "audio", "config")}
        respaldo = {n: sys.modules.get(n) for n in propios}
        sys.modules.update(propios)
        try:
            equipo1._cargados.clear()
            e1 = equipo1.cargar()
            for nombre, modulo in propios.items():
                self.assertIs(sys.modules[nombre], modulo)
            self.assertTrue(hasattr(e1.interbloqueo, "Antecamara"))
            self.assertIs(e1.interbloqueo.config, e1.config)
        finally:
            for nombre, modulo in respaldo.items():
                if modulo is None:
                    sys.modules.pop(nombre, None)
                else:
                    sys.modules[nombre] = modulo

    def test_copia_sin_cambios_y_angulos_del_equipo_1(self):
        e1 = equipo1.cargar()
        self.assertEqual((e1.config.ANGULO_CERRADA, e1.config.ANGULO_ABIERTA), (0, 140))
        self.assertEqual(e1.config.errores_configuracion(), [])
        self.assertIn("interior", e1.config.PUERTAS_REQUIEREN_PRESENCIA)


class LedsFalsos:
    def __init__(self):
        self.escrituras = []

    def led_verde(self, v):
        self.escrituras.append(("verde", v))

    def led_rojo(self, v):
        self.escrituras.append(("rojo", v))


class PruebaSalidasCompartidas(unittest.TestCase):
    def test_el_led_sigue_encendido_si_cualquiera_lo_pide(self):
        hw = LedsFalsos()
        s = equipo1.SalidasCompartidas(hw)
        s.pedir("nodo", "rojo", True)
        for _ in range(5):                     # el supervisor del Equipo 1 cada 0.1 s
            s.pedir("equipo1", "rojo", False)
        self.assertTrue(s.encendido("rojo"))
        s.pedir("nodo", "rojo", False)
        self.assertFalse(s.encendido("rojo"))
        self.assertEqual(hw.escrituras, [("rojo", True), ("rojo", False)])  # solo al cambiar


class PruebaResultados(unittest.TestCase):
    def test_todos_los_resultados_del_equipo_1_tienen_traduccion(self):
        ib = equipo1.cargar().interbloqueo
        del_equipo1 = {ib.ABIERTO, ib.RECHAZADO, ib.BLOQUEADO, ib.EN_ALARMA,
                       ib.YA_ABIERTA, ib.FALLA, ib.SIN_PRESENCIA}
        self.assertEqual(del_equipo1, set(equipo1.RESULTADO_PUERTA))
        for resultado in del_equipo1:
            interno = equipo1.resultado_puerta(resultado)
            if interno is not None:
                self.assertIn(interno, RESULTADO_PUERTA_A_CENTRAL)
        self.assertIsNone(equipo1.resultado_puerta(ib.RECHAZADO))
        self.assertEqual(equipo1.resultado_puerta("ALGO_NUEVO"), "falla_apertura")


class PruebaConsola(unittest.TestCase):
    def setUp(self):
        e1 = equipo1.cargar()
        self.hw = e1.hardware.HardwareSimulado()
        self.bocina = e1.audio.BocinaMuda()
        self.ante = e1.interbloqueo.Antecamara(self.hw, self.bocina, log=lambda m: None)
        self.ante.iniciar(supervisor=False)

    def test_alarma_y_reset(self):
        self.ante.solicitar_apertura("exterior", True)
        consola.ejecutar("forzar int", self.ante)
        self.assertIsNotNone(self.ante.alarma)
        self.assertIn("ALARMA", consola.ejecutar("estado", self.ante))
        self.assertIn("normal", consola.ejecutar("reset", self.ante))
        self.assertIsNone(self.ante.alarma)

    def test_no_hay_autorizar_y_puerta_obligatoria(self):
        self.assertIn("desconocido", consola.ejecutar("autorizar ext", self.ante))
        self.assertIn("Uso", consola.ejecutar("atorar", self.ante))
        self.assertFalse(consola.es_comando("p"))
        self.assertTrue(consola.es_comando("reset"))


if __name__ == "__main__":
    unittest.main()
