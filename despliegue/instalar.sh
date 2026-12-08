#!/usr/bin/env bash
# Instalación del nodo de acceso en la Raspberry Pi (Raspberry Pi OS).
# Hay UNA sola Raspberry para las dos puertas (config/raspberry-unica.toml).
#
#   ./despliegue/instalar.sh                     # entorno y comprobaciones
#   ./despliegue/instalar.sh --apt               # además instala paquetes del sistema
#   ./despliegue/instalar.sh --servicio          # además lo deja como servicio systemd
#   ("unica" como primer argumento se sigue aceptando)
#
# Se ejecuta desde la carpeta del repositorio, con el usuario que correrá el
# nodo (no como root; pide sudo solo para apt y systemd).
set -euo pipefail

if [[ "${1:-}" == "unica" ]]; then shift; fi
case "${1:-}" in
  exterior|interior)
    echo "Ya no hay una Raspberry por puerta: la única Raspberry controla las dos." >&2
    echo "Uso: $0 [--apt] [--servicio]" >&2
    exit 1 ;;
esac
NODO="raspberry-unica"
CONFIG_REL="config/raspberry-unica.toml"
CON_APT=0; CON_SERVICIO=0
for opcion in "$@"; do
  case "$opcion" in
    --apt) CON_APT=1 ;;
    --servicio) CON_SERVICIO=1 ;;
    *) echo "Opción desconocida: $opcion" >&2; exit 1 ;;
  esac
done

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="$RAIZ/$CONFIG_REL"
cd "$RAIZ"

echo "==> Nodo $NODO en $RAIZ"

python3 - <<'PY' || { echo "Se necesita Python 3.11 o posterior (tomllib)." >&2; exit 1; }
import sys
sys.exit(0 if sys.version_info >= (3, 11) else 1)
PY

if [[ $CON_APT -eq 1 ]]; then
  echo "==> Paquetes del sistema"
  sudo apt-get update
  # python3-rpi-lgpio: RPi.GPIO en la Pi 5 (lo usa la capa del Equipo 1).
  sudo apt-get install -y python3-venv python3-rpi-lgpio python3-opencv \
       python3-tk alsa-utils
  # Base de datos: si ya hay un servidor MySQL o MariaDB, no se toca. Si no hay,
  # se instala MySQL 8 cuando el sistema lo ofrece (Ubuntu): el servidor del
  # Equipo 3 corre en esta misma Raspberry y necesita MySQL 8.0.18 o posterior
  # (IDENTIFIED BY RANDOM PASSWORD y TLS automático). Sin MySQL (Raspberry Pi
  # OS), MariaDB, que basta para la base local del nodo.
  if command -v mysqld >/dev/null || command -v mariadbd >/dev/null; then
    echo "    Ya hay servidor de base de datos: $(mysql --version 2>/dev/null)"
  elif apt-cache show mysql-server >/dev/null 2>&1; then
    sudo apt-get install -y mysql-server
  else
    sudo apt-get install -y mariadb-server
  fi
  if mysql --version 2>/dev/null | grep -qi mariadb; then
    echo "    AVISO: es MariaDB. El servidor del Equipo 3 necesita MySQL 8; ver" >&2
    echo "    docs/PRUEBA_SERVIDOR_REAL.md, paso 0." >&2
  fi
fi

echo "==> Entorno de Python (.venv, con los paquetes del sistema visibles para GPIO y OpenCV)"
if [[ ! -d .venv ]]; then
  python3 -m venv --system-site-packages .venv
fi
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements-mobile-api.txt

mkdir -p datos

echo "==> Modelos del reconocimiento facial (YuNet y SFace de OpenCV Zoo en ~/modelos)"
MODELOS="${MODELOS_FACIALES_DIR:-$HOME/modelos}"
mkdir -p "$MODELOS"
ZOO="https://github.com/opencv/opencv_zoo/raw/refs/heads/main/models"
for par in "yunet.onnx|$ZOO/face_detection_yunet/face_detection_yunet_2023mar.onnx" \
           "sface.onnx|$ZOO/face_recognition_sface/face_recognition_sface_2021dec.onnx"; do
  nombre="${par%%|*}"; url="${par#*|}"
  if [[ -s "$MODELOS/$nombre" ]]; then
    echo "    $nombre ya está"
  elif curl -fsSL --retry 2 -o "$MODELOS/$nombre.tmp" "$url"; then
    mv "$MODELOS/$nombre.tmp" "$MODELOS/$nombre"
    echo "    $nombre descargado"
  else
    rm -f "$MODELOS/$nombre.tmp"
    echo "    AVISO: no se pudo descargar $nombre (¿hay internet?). Sin él no hay reconocimiento facial;" >&2
    echo "    el resto del nodo funciona igual. Se puede volver a correr este script después." >&2
  fi
done

echo "==> Comprobaciones"
.venv/bin/python - <<'PY'
import importlib.util
faltan = [m for m in ("RPi.GPIO", "mysql.connector", "cv2")
          if importlib.util.find_spec(m.split(".")[0]) is None]
print("  Faltan módulos:", ", ".join(faltan)) if faltan else print("  Módulos OK")
PY
.venv/bin/python diagnostico/probar.py pines --config "$CONFIG" || true
.venv/bin/python diagnostico/probar.py equipo1 --config "$CONFIG" || true

if [[ $CON_SERVICIO -eq 1 ]]; then
  echo "==> Servicio systemd nodo-acceso"
  UNIDAD=/etc/systemd/system/nodo-acceso.service
  sed -e "s#@RAIZ@#$RAIZ#g" -e "s#@USUARIO@#$(id -un)#g" -e "s#@NODO@#$NODO#g" \
      -e "s#@CONFIG@#$CONFIG#g" \
      despliegue/nodo-acceso.service | sudo tee "$UNIDAD" >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now nodo-acceso
  systemctl --no-pager status nodo-acceso | head -5
fi

cat <<FIN

Listo. Siguientes pasos:
  1. Revisar $CONFIG y los tokens en config/nodo-exterior.toml / nodo-interior.toml.
     La parte física (pines, ángulos, tiempos) es del Equipo 1: equipo1/config.py.
  2. Probar el hardware:   .venv/bin/python diagnostico/probar.py todo --config $CONFIG
  3. Ejecutar el nodo:     cd src && ../.venv/bin/python Main_code.py --config $CONFIG
                           (agregar --solo-botones si no hay pantalla)
FIN
