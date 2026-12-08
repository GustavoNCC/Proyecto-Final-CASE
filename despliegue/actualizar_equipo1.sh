#!/usr/bin/env bash
# Copia la capa física del Equipo 1 (sin modificarla) a equipo1/.
#
#   ./despliegue/actualizar_equipo1.sh /ruta/a/equipo1-Maqueta-e-interbloqueo
#
# Se ejecuta desde la carpeta del repositorio del nodo.
set -euo pipefail

ORIGEN="${1:-}"
if [[ -z "$ORIGEN" || ! -f "$ORIGEN/interbloqueo.py" ]]; then
  echo "Uso: $0 /ruta/a/equipo1-Maqueta-e-interbloqueo   (la carpeta que contiene interbloqueo.py)" >&2
  exit 1
fi

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
DESTINO="$RAIZ/equipo1"
mkdir -p "$DESTINO/sounds"

for archivo in config.py puertas.py interbloqueo.py audio.py hardware.py; do
  cp -p "$ORIGEN/$archivo" "$DESTINO/$archivo"
done
cp -p "$ORIGEN"/sounds/*.wav "$DESTINO/sounds/"

if git -C "$ORIGEN" rev-parse --short HEAD >/dev/null 2>&1; then
  echo "Copiado del commit $(git -C "$ORIGEN" rev-parse --short HEAD) del Equipo 1."
  echo "Actualiza el commit en equipo1/LEEME_COPIA.md."
fi

# Comprueba que la configuración del Equipo 1 coincida con la del nodo.
cd "$RAIZ"
python3 - <<'PY'
import sys
sys.path.insert(0, "src")
from nodo import config
try:
    config.cargar_sistema("config/raspberry-unica.toml")
except config.ErrorConfiguracion as error:
    sys.exit(f"Revisar: {error}")
print("Configuración del Equipo 1 y del nodo: coinciden.")
PY
