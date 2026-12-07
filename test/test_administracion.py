"""Menú de administración: historial local, reglas de alta y baja de usuarios
y rechazo de usuarios dados de baja (sin MySQL: base local simulada)."""
import importlib.util
import sys
import time
import unittest
from unittest.mock import Mock, patch

from nodo.almacen import Almacen


class PruebaHistorialAlmacen(unittest.TestCase):
    def test_guarda_y_lee_del_mas_reciente_al_mas_antiguo(self):
        almacen = Almacen(":memory:")
        almacen.registrar_historial("acceso", "botones", "1111", "autorizado",
                                    en_linea=True, momento=100)
        almacen.registrar_historial("puerta", "botones", "1111", "abierta", momento=101)
        almacen.registrar_historial("admin", "alta_usuario", "Admin (1112)", momento=102)

        filas = almacen.leer_historial()
        self.assertEqual([f["tipo"] for f in filas], ["admin", "puerta", "acceso"])
        self.assertEqual(filas[2]["en_linea"], 1)
        self.assertEqual([f["tipo"] for f in almacen.leer_historial(tipo="acceso")],
                         ["acceso"])
        self.assertEqual(len(almacen.leer_historial(desde=101)), 2)

    def test_conserva_solo_los_ultimos_registros(self):
        almacen = Almacen(":memory:")
        with patch("nodo.almacen.HISTORIAL_MAXIMO", 50):
            for i in range(200):
                almacen.registrar_historial("acceso", "botones", str(i), "autorizado",
                                            momento=i)
        self.assertLessEqual(len(almacen.leer_historial(limite=1000)), 150)
        self.assertEqual(almacen.leer_historial(limite=1)[0]["identificador"], "199")


class _Nodo:
    def __init__(self, puerta):
        self.puerta = puerta
        self.almacen = Almacen(":memory:")


class PruebaGestionSimulada(unittest.TestCase):
    def setUp(self):
        import importlib
        from nodo import base_local_simulada, servicio
        self.simulada = importlib.reload(base_local_simulada)
        modulos = patch.dict(sys.modules)
        modulos.start()
        self.addCleanup(modulos.stop)
        self.simulada.instalar()
        from scripts_db import gestion_admin
        self.gestion = gestion_admin
        self.nodos = [_Nodo("EXTERIOR"), _Nodo("INTERIOR")]
        todos = patch.object(servicio, "todos", return_value=self.nodos)
        todos.start()
        self.addCleanup(todos.stop)

    def test_alta_valida_el_formato_de_los_botones(self):
        with self.assertRaises(ValueError):
            self.gestion.crear_usuario("Ana", "1119", "123412", 1, 2)   # 9 no es botón
        with self.assertRaises(ValueError):
            self.gestion.crear_usuario("Ana", "1234", "1234", 1, 2)     # clave corta
        with self.assertRaises(ValueError):
            self.gestion.crear_usuario("Ana", "1111", "123412", 1, 2)   # ya existe
        nuevo = self.gestion.crear_usuario("Ana", "2341", "123412", 1, 2)
        self.assertIn(nuevo, [u["id_usuario"] for u in self.gestion.listar_usuarios()])

    def test_no_se_borra_a_si_mismo_ni_al_ultimo_administrador(self):
        with self.assertRaises(ValueError):
            self.gestion.eliminar_usuario(2, 2)
        with self.assertRaises(ValueError):
            self.gestion.eliminar_usuario(2, None)   # único administrador activo

    def test_con_historial_se_da_de_baja_y_se_puede_reactivar(self):
        self.simulada.registrar_intento(1, "interfaz_grafica", "autorizado")
        self.assertEqual(self.gestion.eliminar_usuario(1, 2), "desactivado")
        self.assertFalse(self.simulada.obtener_permisos_por_usuario(1)["activo"])
        self.gestion.reactivar_usuario(1, 2)
        self.assertTrue(self.simulada.obtener_permisos_por_usuario(1)["activo"])

    def test_sin_historial_se_elimina_y_queda_en_la_bitacora(self):
        self.assertEqual(self.gestion.eliminar_usuario(3, 2), "eliminado")
        self.assertIsNone(self.simulada.obtener_permisos_por_usuario(3))

        from nodo import historial
        filas = historial.leer(tipo="admin")
        self.assertEqual(filas[0]["metodo"], "borrado_usuario")
        self.assertIn("Administrador Prueba", filas[0]["identificador"])
        self.assertEqual(filas[0]["puerta"], "-")

    def test_la_bitacora_junta_las_dos_puertas(self):
        self.nodos[0].almacen.registrar_historial("acceso", "botones", "1111", "autorizado",
                                                  momento=time.time() - 5)
        self.nodos[1].almacen.registrar_historial("acceso", "facial", "1113", "sin_permiso",
                                                  momento=time.time())
        from nodo import historial
        filas = historial.leer(tipo="acceso", dias=1)
        self.assertEqual([f["puerta"] for f in filas], ["INTERIOR", "EXTERIOR"])
        self.assertEqual(len(historial.leer(resultado="autorizado")), 1)


class PruebaUsuarioDadoDeBaja(unittest.TestCase):
    def test_no_llega_al_servidor_central(self):
        import access_logic
        nodo = Mock()
        usuario = {"id_usuario": 1, "identificador": "1111", "activo": 0,
                   "permiso_apertura": 1, "nombre_rol": "Usuario general",
                   "permiso_administracion": 0}
        with patch.object(access_logic, "_nodo", return_value=nodo), \
                patch.object(access_logic, "buscar_usuario", return_value=usuario), \
                patch.object(access_logic, "obtener_identificador", return_value=usuario):
            self.assertEqual(access_logic.validar_acceso_por_botones("1111", "123123"),
                             "sin_permiso")
            self.assertEqual(access_logic.validar_acceso_por_rostro(1), "sin_permiso")
            self.assertEqual(access_logic.validar_acceso_por_rol("1111", "123123", "general"),
                             "sin_permiso")
        nodo.decidir.assert_not_called()
        self.assertEqual(nodo.registrar_decision_local.call_count, 3)


if __name__ == "__main__":
    unittest.main()


class _CursorCentral:
    """Fake cursor for central_server: answers the SELECTs of guardar_usuario."""

    def __init__(self, usuario, puertas):
        self.usuario, self.puertas = usuario, puertas
        self.sentencias, self._filas, self.lastrowid, self.rowcount = [], [], 9, 1

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        self.sentencias.append((sql, params))
        if sql.startswith("SELECT user_id, is_active FROM users"):
            self._filas = [self.usuario] if self.usuario else []
        elif sql.startswith("SELECT role_id FROM roles"):
            self._filas = [(1,)]
        elif sql.startswith("SELECT d.code FROM door_permissions"):
            self._filas = [(p,) for p in self.puertas]
        else:
            self._filas = []

    def fetchone(self):
        return self._filas[0] if self._filas else None

    def fetchall(self):
        return list(self._filas)

    def close(self):
        pass


def _central_real():
    """The real module: other tests install the simulated one as an attribute of
    the scripts_db package, and ``from scripts_db import ...`` would get it."""
    import importlib
    return importlib.import_module("scripts_db.servidor_central_usuarios")


@unittest.skipUnless(importlib.util.find_spec("mysql"),
                     "mysql-connector-python no está instalado (en la Raspberry sí)")
class PruebaServidorCentral(unittest.TestCase):
    def _guardar(self, usuario, puertas_actuales, puertas_nuevas):
        central = _central_real()
        cursor = _CursorCentral(usuario, puertas_actuales)
        conexion = Mock()
        conexion.cursor.return_value = cursor
        with patch.dict("os.environ", {"CENTRAL_DB_PASSWORD": "x"}), \
                patch.object(central.mysql.connector, "connect", return_value=conexion):
            resultado = central.guardar_usuario("2341", puertas_nuevas)
        return resultado, cursor.sentencias, conexion

    def test_sin_contrasena_no_intenta_conectar(self):
        central = _central_real()
        with patch.dict("os.environ", {}, clear=True), \
                patch.object(central.mysql.connector, "connect") as conectar:
            with self.assertRaises(central.CentralNoConfigurado):
                central.estado_usuarios()
            conectar.assert_not_called()

    def test_alta_nueva_con_sus_puertas(self):
        resultado, sentencias, conexion = self._guardar(None, [], ["EXTERIOR", "INTERIOR"])
        self.assertEqual(resultado, ["EXTERIOR", "INTERIOR"])
        insertados = [p for s, p in sentencias if s.startswith("INSERT INTO door_permissions")]
        self.assertEqual(sorted(p[1] for p in insertados), ["EXTERIOR", "INTERIOR"])
        self.assertTrue(any(s.startswith("INSERT INTO users") for s, _ in sentencias))
        conexion.commit.assert_called_once()

    def test_cambia_puertas_y_reactiva(self):
        _, sentencias, _ = self._guardar((9, 0), ["EXTERIOR"], ["INTERIOR"])
        textos = [s for s, _ in sentencias]
        self.assertTrue(any(s.startswith("UPDATE users SET is_active = TRUE") for s in textos))
        self.assertTrue(any(s.startswith("INSERT INTO door_permissions") for s in textos))
        self.assertTrue(any(s.startswith("DELETE p FROM door_permissions") for s in textos))
        self.assertFalse(any(s.startswith("INSERT INTO users") for s in textos))

    def test_rechaza_puertas_desconocidas(self):
        central = _central_real()
        with patch.dict("os.environ", {"CENTRAL_DB_PASSWORD": "x"}), \
                patch.object(central.mysql.connector, "connect") as conectar:
            with self.assertRaises(ValueError):
                central.guardar_usuario("2341", ["GARAJE"])
            conectar.assert_not_called()


class PruebaCentralSimulado(unittest.TestCase):
    def test_simulado_mantiene_altas_y_bajas(self):
        import importlib
        from nodo import base_local_simulada
        simulada = importlib.reload(base_local_simulada)
        modulos = patch.dict(sys.modules)
        modulos.start()
        self.addCleanup(modulos.stop)
        simulada.instalar()
        central = sys.modules["scripts_db.servidor_central_usuarios"]
        self.assertEqual(central.guardar_usuario("2341", ["INTERIOR"]), ["INTERIOR"])
        self.assertTrue(central.dar_de_baja("2341"))
        self.assertFalse(central.estado_usuarios()["2341"]["activo"])
        self.assertTrue(central.reactivar("2341"))
        self.assertEqual(central.estado_usuarios()["2341"]["puertas"], ["INTERIOR"])



class PruebaMemoriaPresencia(unittest.TestCase):
    """The PIR only sees movement: a detection in the last 10 s counts as
    someone in the antechamber for the interior door."""

    def _adaptador(self, lecturas):
        from nodo.equipo1 import HardwareAntecamara
        hw = Mock()
        hw.leer_pir.side_effect = lecturas
        self.ahora = 100.0
        return HardwareAntecamara(hw, Mock(), memoria_presencia_s=10,
                                  reloj=lambda: self.ahora)

    def test_presencia_reciente_cuenta_solo_en_la_comprobacion(self):
        hw = self._adaptador([True, False, False, False])
        self.assertTrue(hw.leer_pir())          # movement at t=100
        self.ahora = 106.0
        self.assertFalse(hw.leer_pir())         # outside a request: real value
        with hw.presencia_reciente():
            self.assertTrue(hw.leer_pir())      # presence check: 6 s ago counts
            self.assertFalse(hw.leer_pir())     # PIR "at opening": real value

    def test_despues_de_la_ventana_no_cuenta(self):
        hw = self._adaptador([True, False])
        hw.leer_pir()
        self.ahora = 111.0
        with hw.presencia_reciente():
            self.assertFalse(hw.leer_pir())

    def test_otro_hilo_no_usa_la_memoria(self):
        import threading
        hw = self._adaptador([True, False, False])
        hw.leer_pir()
        self.ahora = 103.0
        resultado = []
        with hw.presencia_reciente():
            hilo = threading.Thread(target=lambda: resultado.append(hw.leer_pir()))
            hilo.start(); hilo.join()
            self.assertEqual(resultado, [False])   # Equipo 1 supervisor: real value
            self.assertTrue(hw.leer_pir())
