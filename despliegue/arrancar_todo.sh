#!/usr/bin/env bash
# Arranca TODO en la Raspberry con un solo comando:
#   - Equipo 3: servidor central (uvicorn, HTTPS 8443) con su MySQL.
#   - Equipo 2: el nodo con la pantalla (panel de administración incluido).
#   - Equipo 1: la parte física (servos, LEDs, PIR, botones); la carga el nodo.
#
#   ./despliegue/arrancar_todo.sh               revisa, arranca el servidor y el nodo con pantalla
#   ./despliegue/arrancar_todo.sh --botones     igual, pero el nodo sin pantalla (solo botones)
#   ./despliegue/arrancar_todo.sh --revisar     solo revisa que todo esté listo; no arranca nada
#   ./despliegue/arrancar_todo.sh --configurar  vuelve a preguntar rutas y contraseñas
#
# La primera vez pregunta las rutas y las contraseñas de MySQL y las guarda en
# ~/.config/control-acceso/entorno.env (solo la lee su usuario: permisos 600).
# Las siguientes veces ya no pregunta nada. Ctrl+C cierra el nodo (las puertas
# quedan cerradas) y también el servidor central si lo arrancó este script.
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG_NODO="config/raspberry-unica.toml"
ENTORNO="$HOME/.config/control-acceso/entorno.env"
REGISTROS="$RAIZ/pruebas"
cd "$RAIZ"
USUARIO="${USER:-$(id -un)}"
FECHA="$(date +%Y%m%d-%H%M%S)"

MODO="pantalla"; SOLO_REVISAR=0; RECONFIGURAR=0
for opcion in "$@"; do
  case "$opcion" in
    --botones) MODO="botones" ;;
    --revisar) SOLO_REVISAR=1 ;;
    --configurar) RECONFIGURAR=1 ;;
    -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Opción desconocida: $opcion (use --help)" >&2; exit 2 ;;
  esac
done

verde() { printf '\033[32m%s\033[0m\n' "$*"; }
rojo()  { printf '\033[31m%s\033[0m\n' "$*"; }
ambar() { printf '\033[33m%s\033[0m\n' "$*"; }
FALLAS=0
ok()    { verde "  OK     $1"; }
falla() { rojo  "  FALLA  $1"; [[ -n "${2:-}" ]] && echo "         -> $2"; FALLAS=$((FALLAS + 1)); }
aviso() { ambar "  AVISO  $1"; [[ -n "${2:-}" ]] && echo "         -> $2"; return 0; }

# ---------------------------------------------------------------- configuración
preguntar() {   # preguntar VARIABLE "texto" valor_por_omisión
  local actual="${!1:-$3}" respuesta
  read -rp "$2 [$actual]: " respuesta
  printf -v "$1" '%s' "${respuesta:-$actual}"
}
preguntar_secreto() {   # preguntar_secreto VARIABLE "texto"
  local respuesta
  if [[ -n "${!1:-}" ]]; then
    read -rsp "$2 (Enter = dejar la que ya está, - = borrarla): " respuesta; echo
    [[ -z "$respuesta" ]] && return 0
  else
    read -rsp "$2: " respuesta; echo
  fi
  # "-" o solo espacios = sin contraseña
  if [[ "$respuesta" == "-" || -z "${respuesta//[[:space:]]/}" ]]; then respuesta=""; fi
  printf -v "$1" '%s' "$respuesta"
}

configurar() {
  echo "== Configuración (se guarda en $ENTORNO)"
  echo "   Enter acepta el valor entre corchetes. Las contraseñas no se muestran."
  preguntar CENTRAL "Carpeta del servidor central (Equipo 3)" "$HOME/servidor-central"
  preguntar DB_HOST "MySQL del servidor central: host (127.0.0.1 = esta Raspberry)" "127.0.0.1"
  preguntar DB_PORT "MySQL del servidor central: puerto" "3306"
  preguntar DB_SSL_CA "CA del MySQL central (DB_SSL_CA)" "$CENTRAL/mysql-ca.pem"
  preguntar_secreto DB_PASSWORD "Contraseña de central_server_app (la usa el servidor del Equipo 3)"
  preguntar_secreto CONTROL_ACCESO_ADMIN_DB_PASSWORD "Contraseña de control_acceso_admin (panel de administración)"
  preguntar_secreto CENTRAL_DB_PASSWORD "Contraseña de control_acceso_central (panel -> servidor central; Enter si aún no existe)"
  preguntar MODELOS_FACIALES_DIR "Carpeta de los modelos yunet.onnx y sface.onnx" "$HOME/modelos"

  mkdir -p "$(dirname "$ENTORNO")"
  ( umask 077
    {
      echo "# Generado por despliegue/arrancar_todo.sh --configurar. Contiene contraseñas: no compartir."
      for v in CENTRAL DB_HOST DB_PORT DB_SSL_CA DB_PASSWORD CONTROL_ACCESO_ADMIN_DB_PASSWORD \
               CENTRAL_DB_PASSWORD MODELOS_FACIALES_DIR; do
        printf '%s=%q\n' "$v" "${!v:-}"
      done
    } > "$ENTORNO" )
  chmod 600 "$ENTORNO"
  verde "Guardado en $ENTORNO"
}

if [[ -f "$ENTORNO" ]]; then
  # shellcheck disable=SC1090
  source "$ENTORNO"
  # Una contraseña de solo espacios cuenta como vacía.
  for v in DB_PASSWORD CONTROL_ACCESO_ADMIN_DB_PASSWORD CENTRAL_DB_PASSWORD; do
    [[ -z "${!v//[[:space:]]/}" ]] && printf -v "$v" '%s' ""
  done
fi
if [[ $RECONFIGURAR -eq 1 || ! -f "$ENTORNO" ]]; then
  configurar
fi

# Errores comunes al contestar: la subcarpeta server/ del Equipo 3 en lugar de la
# carpeta del repositorio, o una carpeta en lugar del archivo .pem.
CENTRAL="${CENTRAL%/}"; CENTRAL="${CENTRAL%/server}"
[[ -d "$DB_SSL_CA" ]] && DB_SSL_CA="${DB_SSL_CA%/}/mysql-ca.pem"

# ------------------------------------------------------------ variables de todos
# Equipo 3 (servidor central): server/database.py lee DB_PASSWORD, DB_SSL_CA y DB_PORT
# (DB_HOST, DB_USER y DB_NAME solo si su servidor ya tiene ese cambio).
export DB_PASSWORD DB_SSL_CA DB_PORT DB_HOST
# Equipo 2 (panel de administración): base local y base central.
export CONTROL_ACCESO_ADMIN_DB_PASSWORD
export CENTRAL_DB_PASSWORD CENTRAL_DB_HOST="$DB_HOST" CENTRAL_DB_PORT="$DB_PORT"
if [[ "$DB_HOST" != "127.0.0.1" && "$DB_HOST" != "localhost" ]]; then
  export CENTRAL_DB_SSL_CA="$DB_SSL_CA"
fi
# Reconocimiento facial: siempre en la carpeta configurada.
export MODELOS_FACIALES_DIR
unset YUNET_MODEL_PATH SFACE_MODEL_PATH
# Pantalla: también funciona si se entra por SSH (usa la del escritorio).
export DISPLAY="${DISPLAY:-:0}"
export PYTHONUNBUFFERED=1

PY_NODO="python3"; [[ -x "$RAIZ/.venv/bin/python" ]] && PY_NODO="$RAIZ/.venv/bin/python"
# Python del servidor del Equipo 3: su .venv (o venv), o el python3 del sistema
# si ya tiene sus paquetes (uvicorn, fastapi, mysql-connector).
PY_CENTRAL="$CENTRAL/.venv/bin/python"
for candidato in "$CENTRAL/.venv/bin/python" "$CENTRAL/venv/bin/python" "$CENTRAL/env/bin/python"; do
  if [[ -x "$candidato" ]]; then PY_CENTRAL="$candidato"; break; fi
done
if [[ ! -x "$PY_CENTRAL" ]] && python3 -c "import uvicorn, fastapi, mysql.connector" 2>/dev/null; then
  PY_CENTRAL="$(command -v python3)"
fi

URL_SERVIDOR="$(grep -m1 -E '^url *=' "$RAIZ/config/nodo-exterior.toml" | cut -d'"' -f2 || true)"
CA_SERVIDOR="$(grep -m1 -E '^ca *=' "$RAIZ/config/nodo-exterior.toml" | cut -d'"' -f2 || true)"
SERVIDOR_LOCAL=0
case "$URL_SERVIDOR" in https://127.0.0.1:*|https://localhost:*) SERVIDOR_LOCAL=1 ;; esac
PUERTO_SERVIDOR="${URL_SERVIDOR##*:}"; PUERTO_SERVIDOR="${PUERTO_SERVIDOR%%/*}"

salud() {   # 0 si el servidor central responde /api/v1/health
  curl -fsS --max-time 3 -k "${URL_SERVIDOR%/}/api/v1/health" >/dev/null 2>&1
}

# ------------------------------------------------------------------- revisión
echo
echo "== Revisión ($RAIZ)"

echo "-- General"
command -v mysql >/dev/null && ok "Cliente de MySQL instalado" \
  || falla "No está el cliente de MySQL" "sudo apt install mysql-client (o ./despliegue/instalar.sh --apt)"
if systemctl is-active --quiet mysql 2>/dev/null || systemctl is-active --quiet mariadb 2>/dev/null; then
  ok "MySQL corriendo"
else
  falla "MySQL no está corriendo" "sudo systemctl start mysql"
fi
[[ -x "$RAIZ/.venv/bin/python" ]] && ok "Entorno de Python del nodo (.venv)" \
  || falla "Falta $RAIZ/.venv" "./despliegue/instalar.sh"
for s in "$RAIZ"/despliegue/*.sh; do
  if grep -q $'\r' "$s"; then
    falla "$(basename "$s") tiene saltos de línea de Windows" "sed -i 's/\\r\$//' despliegue/*.sh"
  fi
done

echo "-- Equipo 1 (parte física)"
[[ -d "$RAIZ/equipo1" ]] && ok "Carpeta equipo1/" || falla "Falta la carpeta equipo1/" "Copiar el paquete completo del nodo"
if id -nG | grep -qw gpio; then ok "Usuario $USUARIO en el grupo gpio"
else aviso "El usuario $USUARIO no está en el grupo gpio" "sudo usermod -aG gpio $USUARIO  (y volver a iniciar sesión)"; fi

echo "-- Equipo 2 (nodo y panel)"
set +e
"$PY_NODO" - <<'EOF'
import contextlib, io, os, sys
sys.path.insert(0, "src")
fallas = 0
def ok(t): print(f"\033[32m  OK     {t}\033[0m")
def falla(t, a=""):
    global fallas; fallas += 1
    print(f"\033[31m  FALLA  {t}\033[0m" + (f"\n         -> {a}" if a else ""))
def aviso(t, a=""):
    print(f"\033[33m  AVISO  {t}\033[0m" + (f"\n         -> {a}" if a else ""))
def pista(e):
    t = str(e)
    if "1045" in t: return "Contraseña equivocada: ./despliegue/arrancar_todo.sh --configurar (o cambiarla en MySQL)"
    if "1044" in t or "1142" in t: return "La cuenta no tiene permisos: aplicar su grant_*.sql con mysql -u root -p"
    if "1146" in t or "1049" in t: return "Faltan tablas o la base: ./despliegue/preparar_base_local.sh"
    if "2003" in t or "2002" in t: return "MySQL no responde: sudo systemctl start mysql"
    return ""

for modulo in ("mysql.connector", "cv2", "numpy", "tkinter"):
    try:
        __import__(modulo); ok(f"import {modulo}")
    except Exception as e:
        falla(f"import {modulo}: {e}", "./despliegue/instalar.sh --apt")

try:
    from scripts_db.db_conexion import buscar_usuario
    with contextlib.redirect_stdout(io.StringIO()):
        u = buscar_usuario("1112", "112233")
    if u: ok(f"Base local control_acceso (1112 = {u['nombre']})")
    else: aviso("Base local: no está el administrador de prueba 1112/112233", "Normal si ya lo cambiaron")
except Exception as e:
    falla(f"Base local control_acceso: {e}",
          "./despliegue/preparar_base_local.sh --reparar  (contraseña y permisos de la cuenta control_acceso)"
          if "1045" in str(e) or "1142" in str(e) or "1044" in str(e)
          else pista(e) or "./despliegue/preparar_base_local.sh --reparar")

if not os.environ.get("CONTROL_ACCESO_ADMIN_DB_PASSWORD"):
    falla("Sin contraseña de control_acceso_admin: el panel no podrá leer usuarios",
          "./despliegue/arrancar_todo.sh --configurar")
else:
    try:
        from scripts_db.db_conexion_admin import conectar_bd_admin
        conectar_bd_admin().close(); ok("Cuenta control_acceso_admin (panel)")
    except Exception as e:
        falla(f"Cuenta control_acceso_admin: {e}", pista(e))

if not os.environ.get("CENTRAL_DB_PASSWORD"):
    aviso("Sin contraseña de control_acceso_central: el panel no dará de alta en el servidor central",
          "Crear la cuenta (grant_central_sync.sql) y ./despliegue/arrancar_todo.sh --configurar")
else:
    try:
        from scripts_db import servidor_central_usuarios as c
        n = len(c.estado_usuarios()); ok(f"Cuenta control_acceso_central ({n} usuarios en central_server)")
    except ImportError:
        aviso("Falta src/scripts_db/servidor_central_usuarios.py", "Copiar los archivos nuevos del nodo")
    except Exception as e:
        falla(f"Cuenta control_acceso_central: {e}", pista(e) or "Aplicar grant_central_sync.sql")

carpeta = os.environ.get("MODELOS_FACIALES_DIR", "")
for nombre, minimo in (("yunet.onnx", 100_000), ("sface.onnx", 10_000_000)):
    ruta = os.path.join(carpeta, nombre)
    if os.path.isfile(ruta) and os.path.getsize(ruta) >= minimo:
        ok(f"Modelo {ruta}")
    else:
        falla(f"Falta o está incompleto {ruta} (reconocimiento facial)",
              "./despliegue/instalar.sh (descarga los modelos; necesita internet)")
sys.exit(min(fallas, 100))
EOF
FALLAS=$((FALLAS + $?))
set -e

echo "-- Conexión nodo -> servidor central"
if [[ -z "$URL_SERVIDOR" || "$URL_SERVIDOR" == *servidor-central.local* ]]; then
  falla "El nodo no tiene la dirección del servidor ($URL_SERVIDOR)" \
        "./despliegue/configurar_servidor.sh https://127.0.0.1:8443 certs/ca.pem"
else
  ok "El nodo usa $URL_SERVIDOR"
fi
[[ -n "$CA_SERVIDOR" && -f "$RAIZ/$CA_SERVIDOR" ]] && ok "CA del servidor ($CA_SERVIDOR)" \
  || falla "Falta la CA del servidor ($CA_SERVIDOR)" "./despliegue/configurar_servidor.sh ..."
for puerta in exterior interior; do
  [[ -s "$RAIZ/certs/token-$puerta.txt" ]] && ok "Token del nodo-$puerta" \
    || falla "Falta certs/token-$puerta.txt" "issue_node_token en el Equipo 3 y ./despliegue/configurar_servidor.sh"
done

echo "-- Equipo 3 (servidor central)"
if [[ $SERVIDOR_LOCAL -eq 1 ]]; then
  if [[ ! -d "$CENTRAL/server" ]]; then
    falla "No está el servidor del Equipo 3 en $CENTRAL" \
          "./despliegue/arrancar_todo.sh --configurar (carpeta del repositorio clonado)"
  elif [[ -x "$PY_CENTRAL" ]]; then
    ok "Servidor en $CENTRAL (Python: $PY_CENTRAL)"
  else
    falla "El servidor del Equipo 3 no tiene su entorno de Python" \
          "cd $CENTRAL && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  fi
  for f in servidor-central.pem servidor-central.key; do
    [[ -f "$RAIZ/certs/$f" ]] && ok "certs/$f" \
      || falla "Falta certs/$f" "./despliegue/generar_certificados.sh certs"
  done
  [[ -f "$DB_SSL_CA" ]] && ok "DB_SSL_CA ($DB_SSL_CA)" \
    || falla "Falta DB_SSL_CA ($DB_SSL_CA)" "sudo cp /var/lib/mysql/ca.pem \"$DB_SSL_CA\" && sudo chown $USER: \"$DB_SSL_CA\""
  if [[ -x "$PY_CENTRAL" ]]; then
    if salida="$(cd "$CENTRAL" && "$PY_CENTRAL" -m server.database 2>&1)"; then
      ok "MySQL del servidor central: $(echo "$salida" | tail -1)"
    else
      falla "El servidor central no entra a su MySQL: $(echo "$salida" | tail -1)" \
            "Revisar la contraseña de central_server_app: ./despliegue/arrancar_todo.sh --configurar"
    fi
  fi
elif [[ "$URL_SERVIDOR" != *servidor-central.local* && -n "$URL_SERVIDOR" ]]; then
  ok "Servidor central remoto ($URL_SERVIDOR): no se arranca aquí"
fi
salud && ok "El servidor central ya responde" || true

echo
if [[ $FALLAS -gt 0 ]]; then
  rojo "Hay $FALLAS problema(s). Corrija lo marcado con FALLA y vuelva a correr este script."
  [[ $SOLO_REVISAR -eq 1 ]] && exit 1
  read -rp "¿Arrancar de todos modos? [s/N]: " seguir
  [[ "$seguir" == [sS]* ]] || exit 1
else
  verde "Todo listo."
fi
[[ $SOLO_REVISAR -eq 1 ]] && exit 0

# ------------------------------------------------------------------ arranque
mkdir -p "$REGISTROS"
PID_SERVIDOR=""
terminar() {
  if [[ -n "$PID_SERVIDOR" ]] && kill -0 "$PID_SERVIDOR" 2>/dev/null; then
    echo "Cerrando el servidor central (pid $PID_SERVIDOR)..."
    kill "$PID_SERVIDOR" 2>/dev/null || true
    wait "$PID_SERVIDOR" 2>/dev/null || true
  fi
}
trap terminar EXIT

if [[ $SERVIDOR_LOCAL -eq 1 ]] && ! salud; then
  LOG_SERVIDOR="$REGISTROS/servidor-central-$FECHA.log"
  echo "== Arrancando el servidor central (Equipo 3) en el puerto $PUERTO_SERVIDOR. Registro: $LOG_SERVIDOR"
  ( cd "$CENTRAL" && exec "$PY_CENTRAL" -m uvicorn server.api:app --host 0.0.0.0 --port "$PUERTO_SERVIDOR" \
      --ssl-certfile "$RAIZ/certs/servidor-central.pem" \
      --ssl-keyfile "$RAIZ/certs/servidor-central.key" ) > "$LOG_SERVIDOR" 2>&1 &
  PID_SERVIDOR=$!
  for _ in $(seq 1 30); do
    salud && break
    if ! kill -0 "$PID_SERVIDOR" 2>/dev/null; then
      rojo "El servidor central se cerró al arrancar. Últimas líneas de $LOG_SERVIDOR:"
      tail -15 "$LOG_SERVIDOR"; exit 1
    fi
    sleep 1
  done
  salud && verde "Servidor central en línea." \
        || ambar "El servidor central todavía no responde; el nodo decidirá con su caché mientras tanto."
fi

LOG_NODO="$REGISTROS/nodo-$FECHA.log"
opciones=(); [[ "$MODO" == "botones" ]] && opciones=(--solo-botones)
echo "== Arrancando el nodo (Equipos 1 y 2, modo $MODO). Registro: $LOG_NODO  (Ctrl+C para terminar)"
cd "$RAIZ/src"
set +e
"$PY_NODO" -u Main_code.py "${opciones[@]}" --config "../$CONFIG_NODO" 2>&1 \
  | ( trap '' INT; tee "$LOG_NODO" )
estado=${PIPESTATUS[0]}
set -e
exit "$estado"
