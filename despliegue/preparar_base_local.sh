#!/usr/bin/env bash
# Base local del prototipo (MariaDB/MySQL) en la Raspberry, con los usuarios de
# prueba 1111, 1112, 1113 y 1121. Sigue docs/prototipo/installation.md.
#
#   ./despliegue/preparar_base_local.sh             crea la base si no existe y la comprueba
#   ./despliegue/preparar_base_local.sh --reparar   base que ya existía pero el programa no puede leer
#   ./despliegue/preparar_base_local.sh --revisar   solo muestra cómo está la base (para mandarlo al Equipo 2)
#   ./despliegue/preparar_base_local.sh --recrear   respalda la base existente, la borra y la crea de nuevo
#   ./despliegue/preparar_base_local.sh --panel     cuentas del panel de administración (pide contraseñas)
#
# - Si la base control_acceso NO existe (o existe vacía): la crea con db_squema.sql y las
#   migraciones en orden, y pone a la cuenta control_acceso la contraseña que
#   usa el programa (DB_PASSWORD de src/scripts_db/db_conexion.py).
# - Si ya existe: no la modifica; solo comprueba que el programa la puede leer.
# - Con --reparar (base existente): pone a control_acceso la contraseña del
#   programa, aplica las migraciones que falten (solo las que se pueden repetir
#   sin riesgo) y vuelve a dar los permisos. No borra ni cambia usuarios ni
#   registros.
# - Con --recrear: primero guarda un respaldo (mysqldump) en datos/, pide
#   escribir BORRAR para confirmar y crea la base del prototipo desde cero.
# - Con --panel (base ya creada): crea o actualiza control_acceso_admin (grant_admin_permissions.sql
#   y grant_admin_gestion.sql) y, si existe la base central_server del Equipo 3,
#   control_acceso_central (grant_central_sync.sql). Las contraseñas no se guardan aquí:
#   arrancar_todo.sh las pide y las guarda en ~/.config/control-acceso/entorno.env.
# Necesita MySQL instalado (./despliegue/instalar.sh --apt) y sudo.
# Mientras la base no esté lista, las pruebas se pueden hacer con
# './despliegue/pruebas_raspberry.sh nodo --base-simulada'.
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PY="python3"
[[ -x "$RAIZ/.venv/bin/python" ]] && PY="$RAIZ/.venv/bin/python"
MYSQL=(sudo mysql)
MYSQLDUMP=(sudo mysqldump)
MODO="${1:-}"
case "$MODO" in
  ""|--reparar|--revisar|--recrear|--panel) ;;
  *) echo "Uso: $0 [--reparar | --revisar | --recrear | --panel]" >&2; exit 2 ;;
esac

if command -v mysql >/dev/null && ! sudo mysql -e "SELECT 1" >/dev/null 2>&1; then
  # root de MySQL con contraseña (no entra con sudo solo): se pide una vez y
  # se pasa por MYSQL_PWD para no escribirla en la línea de comandos.
  echo "sudo mysql no entra: el usuario root de MySQL tiene contraseña."
  read -rsp "Contraseña de root de MySQL: " MYSQL_PWD; echo
  export MYSQL_PWD
  MYSQL=(mysql -u root)
  MYSQLDUMP=(mysqldump -u root)
  if ! "${MYSQL[@]}" -e "SELECT 1" >/dev/null; then
    echo "No se pudo entrar como root de MySQL con esa contraseña." >&2
    exit 1
  fi
fi

if ! command -v mysql >/dev/null; then
  echo "No está instalado MariaDB/MySQL. Ejecutar: ./despliegue/instalar.sh --apt" >&2
  exit 1
fi

if [[ "$MODO" == "--revisar" ]]; then
  "${MYSQL[@]}" -t <<'EOF' 2>&1 || true
SELECT VERSION() AS version;
SELECT TABLE_NAME AS tabla, ENGINE AS motor, TABLE_ROWS AS filas_aprox
  FROM information_schema.TABLES WHERE TABLE_SCHEMA = 'control_acceso' ORDER BY TABLE_NAME;
SELECT TABLE_NAME AS tabla, COLUMN_NAME AS columna, COLUMN_TYPE AS tipo, COLUMN_KEY AS llave
  FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = 'control_acceso'
  AND TABLE_NAME IN ('usuarios', 'roles', 'intentos_acceso', 'embeddings_faciales')
  ORDER BY TABLE_NAME, ORDINAL_POSITION;
SELECT User AS cuenta, Host AS equipo FROM mysql.user WHERE User LIKE 'control_acceso%';
EOF
  "${MYSQL[@]}" -e "SHOW GRANTS FOR 'control_acceso'@'localhost'" 2>&1 || true
  echo "Copien todo lo de arriba y mándenselo al Equipo 2."
  exit 0
fi

if [[ "$MODO" == "--panel" ]]; then
  cd "$RAIZ/src/scripts_db"
  if [[ -z "$("${MYSQL[@]}" -N -e "SHOW DATABASES LIKE 'control_acceso'")" ]]; then
    echo "Primero la base: ./despliegue/preparar_base_local.sh" >&2
    exit 1
  fi
  cuenta() {   # cuenta, archivo(s) de permisos
    local nombre="$1"; shift
    local clave
    read -rsp "Contraseña para $nombre (nueva o la que ya tiene): " clave; echo
    if [[ -z "$clave" || "$clave" == *"'"* || "$clave" == *"\\"* ]]; then
      echo "    Contraseña vacía o con comillas/diagonales: no se cambió $nombre." >&2
      return 1
    fi
    "${MYSQL[@]}" <<EOF
CREATE USER IF NOT EXISTS '$nombre'@'localhost' IDENTIFIED BY '$clave';
ALTER USER '$nombre'@'localhost' IDENTIFIED BY '$clave';
EOF
    local archivo
    for archivo in "$@"; do
      echo "    $archivo"
      "${MYSQL[@]}" < "$archivo"
    done
    echo "    OK: $nombre"
  }
  echo "==> Cuenta del panel en la base local (control_acceso_admin)"
  cuenta control_acceso_admin grant_admin_permissions.sql grant_admin_gestion.sql
  if [[ -n "$("${MYSQL[@]}" -N -e "SHOW DATABASES LIKE 'central_server'")" ]]; then
    echo "==> Cuenta del panel en la base del Equipo 3 (control_acceso_central)"
    echo "    Solo con el visto bueno del Equipo 3 (docs/CONTRATO_API.md §6)."
    read -rp "    ¿Crearla ahora? [s/N] " respuesta
    if [[ "$respuesta" == [sS] ]]; then
      cuenta control_acceso_central grant_central_sync.sql
    fi
  else
    echo "==> No existe la base central_server: se omite control_acceso_central."
  fi
  echo "Listo. ./despliegue/arrancar_todo.sh --configurar pide estas contraseñas y las guarda."
  exit 0
fi

cd "$RAIZ/src/scripts_db"
CLAVE="$("$PY" - db_conexion.py <<'EOF'
import ast, sys
for nodo in ast.parse(open(sys.argv[1], encoding="utf-8").read()).body:
    if isinstance(nodo, ast.Assign) and any(getattr(t, "id", "") == "DB_PASSWORD" for t in nodo.targets):
        print(nodo.value.value)
EOF
)"
if [[ -z "$CLAVE" || "$CLAVE" == *"'"* || "$CLAVE" == *"\\"* ]]; then
  echo "No se pudo leer DB_PASSWORD de src/scripts_db/db_conexion.py" >&2
  exit 1
fi

cuenta_del_programa() {
  "${MYSQL[@]}" <<EOF
CREATE USER IF NOT EXISTS 'control_acceso'@'localhost' IDENTIFIED BY '$CLAVE';
ALTER USER 'control_acceso'@'localhost' IDENTIFIED BY '$CLAVE';
FLUSH PRIVILEGES;
EOF
  echo "    Cuenta control_acceso con la contraseña de db_conexion.py"
}

if [[ "$MODO" == "--recrear" && -n "$("${MYSQL[@]}" -N -e "SHOW DATABASES LIKE 'control_acceso'")" ]]; then
  mkdir -p "$RAIZ/datos"
  RESPALDO="$RAIZ/datos/respaldo-control_acceso-$(date +%Y%m%d-%H%M%S).sql"
  echo "==> Respaldo de la base actual en $RESPALDO"
  "${MYSQLDUMP[@]}" --databases control_acceso > "$RESPALDO"
  echo "La base control_acceso se va a BORRAR y crear de nuevo con los usuarios de prueba."
  echo "El respaldo queda en el archivo de arriba. Para confirmar escriban BORRAR:"
  read -r confirmacion
  if [[ "$confirmacion" != "BORRAR" ]]; then
    echo "Cancelado: no se borró nada."
    exit 1
  fi
  "${MYSQL[@]}" -e "DROP DATABASE control_acceso"
fi

EXISTE="$("${MYSQL[@]}" -N -e "SHOW DATABASES LIKE 'control_acceso'")"
TABLAS=0
TIENE_USUARIOS=0
if [[ -n "$EXISTE" ]]; then
  TABLAS="$("${MYSQL[@]}" -N -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = 'control_acceso'")"
  TIENE_USUARIOS="$("${MYSQL[@]}" -N -e "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = 'control_acceso' AND TABLE_NAME = 'usuarios'")"
fi

if [[ -n "$EXISTE" && "$TABLAS" -gt 0 && "$TIENE_USUARIOS" -eq 0 ]]; then
  echo "La base control_acceso existe pero no es la del prototipo (no tiene la tabla usuarios)." >&2
  echo "No se modifica. Tablas que tiene:" >&2
  "${MYSQL[@]}" -N -e "SHOW TABLES FROM control_acceso" >&2
  echo "Mándenle esta salida al Equipo 2. Mientras tanto: ./despliegue/pruebas_raspberry.sh nodo --base-simulada" >&2
  exit 1
fi

if [[ -z "$EXISTE" || "$TABLAS" -eq 0 ]]; then
  # No existe, o existe pero está vacía: se crea completa (no hay nada que perder).
  echo "==> Creando la base control_acceso"
  for archivo in db_squema.sql add_biometric_table.sql grant_delete_embeddings.sql \
                 add_user_active_flag.sql add_mobile_auth.sql add_mobile_method.sql \
                 add_mobile_biometrics.sql; do
    echo "    $archivo"
    "${MYSQL[@]}" < "$archivo"
  done
  cuenta_del_programa
elif [[ "$MODO" == "--reparar" ]]; then
  echo "==> Reparando la base control_acceso existente (no se borra nada)"
  cuenta_del_programa
  # add_biometric_table.sql NO se repite completo: su ALTER de 'mecanismo'
  # quitaría 'app_movil' en una base que ya lo tiene. Aquí solo su tabla y
  # 'facial' si falta.
  "${MYSQL[@]}" --force <<'EOF' || AVISOS=1
USE control_acceso;
CREATE TABLE IF NOT EXISTS embeddings_faciales (
    id_embedding INT AUTO_INCREMENT PRIMARY KEY,
    id_usuario INT NOT NULL,
    embedding BLOB NOT NULL,
    modelo VARCHAR(50) NOT NULL,
    fecha_registro DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (id_usuario) REFERENCES usuarios(id_usuario) ON DELETE CASCADE
);
SET @tipo = (SELECT COLUMN_TYPE FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = 'control_acceso' AND TABLE_NAME = 'intentos_acceso'
               AND COLUMN_NAME = 'mecanismo');
SET @instruccion = IF(@tipo IS NULL OR @tipo LIKE '%''facial''%',
    'SELECT ''mecanismo ya acepta facial'' AS info',
    CONCAT('ALTER TABLE intentos_acceso MODIFY mecanismo ',
           LEFT(@tipo, LENGTH(@tipo) - 1), ',''facial'') NOT NULL'));
PREPARE paso FROM @instruccion;
EXECUTE paso;
DEALLOCATE PREPARE paso;
EOF
  for archivo in add_user_active_flag.sql add_mobile_auth.sql add_mobile_method.sql \
                 add_mobile_biometrics.sql; do
    echo "    $archivo"
    "${MYSQL[@]}" --force < "$archivo" >/dev/null || AVISOS=1
  done
  "${MYSQL[@]}" --force <<'EOF' || AVISOS=1
GRANT SELECT ON control_acceso.usuarios TO 'control_acceso'@'localhost';
GRANT SELECT ON control_acceso.roles TO 'control_acceso'@'localhost';
GRANT INSERT ON control_acceso.intentos_acceso TO 'control_acceso'@'localhost';
GRANT SELECT, INSERT, DELETE ON control_acceso.embeddings_faciales TO 'control_acceso'@'localhost';
GRANT SELECT ON control_acceso.embeddings_faciales_activos TO 'control_acceso'@'localhost';
FLUSH PRIVILEGES;
EOF
  if [[ ${AVISOS:-0} -eq 1 ]]; then
    echo "    Algunos pasos fallaron (ver arriba): la base no tiene la misma estructura que la"
    echo "    del prototipo. Se aplicó lo demás; la comprobación de abajo dice si alcanza."
  else
    echo "    Migraciones y permisos al día"
  fi
else
  echo "La base control_acceso ya existe: no se modifica."
fi

echo "==> Comprobando que el programa lee la base"
cd "$RAIZ/src"
"$PY" - <<'EOF'
import sys
try:
    from scripts_db.db_conexion import buscar_usuario
    usuario = buscar_usuario("1111", "123123")
except Exception as error:
    texto = str(error)
    print(f"    FALLA: {texto}")
    if "1044" in texto or "1142" in texto or "command denied" in texto:
        print("    La cuenta control_acceso no tiene permisos sobre la base.\n"
              "    Solución: ./despliegue/preparar_base_local.sh --reparar")
    elif "Access denied" in texto or "1045" in texto:
        print("    La cuenta control_acceso tiene otra contraseña que la del programa.\n"
              "    Solución: ./despliegue/preparar_base_local.sh --reparar")
    elif "1146" in texto or "1054" in texto:
        print("    A la base le faltan tablas o columnas (migraciones).\n"
              "    Solución: ./despliegue/preparar_base_local.sh --reparar")
    elif "2002" in texto or "2003" in texto:
        print("    MariaDB no está corriendo: sudo systemctl start mariadb")
    print("    Si --reparar no alcanza: ./despliegue/preparar_base_local.sh --revisar y mandar la salida\n"
          "    al Equipo 2 (o --recrear, que respalda y crea la base de cero).\n"
          "    Mientras tanto se puede probar con: ./despliegue/pruebas_raspberry.sh nodo --base-simulada")
    sys.exit(1)
if usuario:
    print(f"    OK: 1111 = {usuario['nombre']} ({usuario['nombre_rol']})")
else:
    print("    FALLA: la base no tiene el usuario de prueba 1111 con clave 123123.\n"
          "    Revisar con: sudo mysql -e \"SELECT identificador, nombre FROM control_acceso.usuarios\"")
    sys.exit(1)
EOF
