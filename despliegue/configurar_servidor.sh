#!/usr/bin/env bash
# Conecta el nodo al servidor REAL del Equipo 3. Solo modifica la sección
# [servidor] de config/nodo-exterior.toml y config/nodo-interior.toml.
#
#   ./despliegue/configurar_servidor.sh [url] [certificado]
#
# Sin argumentos usa el servidor en la misma Raspberry: https://127.0.0.1:8443
# y certs/ca.pem (la CA de despliegue/generar_certificados.sh). Con esos
# valores los TOML ya están así en el repositorio y no cambian (git limpio).
#
# - El certificado es la CA (o el certificado autofirmado) con que se verifica
#   el HTTPS del servidor; se copia a certs/servidor-ca.pem.
# - Pide los dos tokens (no se ven al escribirlos) y los guarda en
#   certs/token-exterior.txt y certs/token-interior.txt, fuera de git.
# Después: CONFIG=config/raspberry-unica.toml ./despliegue/pruebas_raspberry.sh contrato
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
cd "$RAIZ"
PY="python3"
[[ -x .venv/bin/python ]] && PY="$RAIZ/.venv/bin/python"

if [[ $# -gt 2 || "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
URL="${1:-https://127.0.0.1:8443}"
URL="${URL%/}"
CA_ORIGEN="${2:-certs/ca.pem}"
if [[ "$URL" != https://* ]]; then
  echo "La URL debe empezar con https:// (acuerdo con el Equipo 3: HTTPS en 8443)." >&2
  exit 2
fi
if [[ ! -s "$CA_ORIGEN" ]]; then
  echo "No existe el certificado: $CA_ORIGEN" >&2
  exit 2
fi

mkdir -p certs
if [[ "$(realpath "$CA_ORIGEN")" != "$(realpath -m certs/servidor-ca.pem)" ]]; then
  cp "$CA_ORIGEN" certs/servidor-ca.pem
fi

read -rsp "Token de nodo-exterior: " TOKEN_EXT; echo
read -rsp "Token de nodo-interior: " TOKEN_INT; echo
if [[ -z "$TOKEN_EXT" || -z "$TOKEN_INT" ]]; then
  echo "Faltan tokens; no se cambió nada." >&2
  exit 1
fi
if [[ "$TOKEN_EXT" == "$TOKEN_INT" ]]; then
  echo "Los dos tokens son iguales: cada puerta tiene el suyo. No se cambió nada." >&2
  exit 1
fi
( umask 077
  printf '%s\n' "$TOKEN_EXT" > certs/token-exterior.txt
  printf '%s\n' "$TOKEN_INT" > certs/token-interior.txt )

"$PY" - "$URL" <<'PY'
import re, sys
from pathlib import Path
url = sys.argv[1]
for puerta in ("exterior", "interior"):
    ruta = Path(f"config/nodo-{puerta}.toml")
    valores = {"url": f'"{url}"', "ca": '"certs/servidor-ca.pem"', "token": '""',
               "token_archivo": f'"certs/token-{puerta}.txt"'}
    salida, seccion, puestos = [], None, set()
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*\[([^\]]+)\]", linea)
        if m:
            if seccion == "servidor":
                salida.extend(f"{k} = {v}" for k, v in valores.items() if k not in puestos)
            seccion = m[1].strip()
        clave = re.match(r"\s*(url|ca|token|token_archivo)\s*=", linea)
        if seccion == "servidor" and clave:
            k = clave[1]
            if k in puestos:
                continue                      # token_archivo ya se puso junto a token
            comentario = linea[linea.index("#"):] if "#" in linea.split("=", 1)[1] else ""
            linea = f"{k} = {valores[k]}" + (f"   {comentario}" if comentario else "")
            puestos.add(k)
            salida.append(linea)
            if k == "token" and "token_archivo" not in puestos:
                salida.append(f"token_archivo = {valores['token_archivo']}")
                puestos.add("token_archivo")
            continue
        salida.append(linea)
    if seccion == "servidor":
        salida.extend(f"{k} = {v}" for k, v in valores.items() if k not in puestos)
    nuevo = "\n".join(salida) + "\n"
    if nuevo == ruta.read_text(encoding="utf-8"):
        print(f"  {ruta}: ya apuntaba a {url} (sin cambios)")
    else:
        ruta.write_text(nuevo, encoding="utf-8")
        print(f"  {ruta}: url, ca y token_archivo actualizados")
PY

"$PY" - <<'PY'
import sys
sys.path.insert(0, "src")
from nodo import config
s = config.cargar_sistema("config/raspberry-unica.toml")
for n in s.nodos:
    print(f"  {n.nodo.id}: {n.servidor.url}  token de {len(n.servidor.token)} caracteres")
PY
echo
echo "Listo. Siguiente paso:"
echo "  CONFIG=config/raspberry-unica.toml ./despliegue/pruebas_raspberry.sh contrato --identificador 1111"
