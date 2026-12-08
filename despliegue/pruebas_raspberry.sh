#!/usr/bin/env bash
# Pruebas reales del nodo en la Raspberry, sin depender del servidor del Equipo 3.
# Guía paso a paso: docs/PRUEBAS_RASPBERRY.md
#
#   ./despliegue/pruebas_raspberry.sh servidor       terminal 1: servidor central simulado (HTTPS 8443 + token)
#   ./despliegue/pruebas_raspberry.sh nodo           terminal 2: el programa del nodo con el hardware real
#   ./despliegue/pruebas_raspberry.sh diagnostico    pines, botones, PIR, salidas, servos, Equipo 1 y red
#   ./despliegue/pruebas_raspberry.sh contrato       revisa que el servidor cumpla el contrato (también el del Equipo 3)
#   ./despliegue/pruebas_raspberry.sh bitacora       lo que llegó al servidor
#   ./despliegue/pruebas_raspberry.sh caida 60       el servidor deja de responder 60 s (pruebas sin conexión)
#   ./despliegue/pruebas_raspberry.sh app 1111 INTERIOR   orden de apertura de la app móvil
#   ./despliegue/pruebas_raspberry.sh empaquetar     junta los registros en un .zip para mandarlo al Equipo 2
#   ./despliegue/pruebas_raspberry.sh limpiar        borra la caché y la bandeja de prueba (empezar de cero)
#
# Opciones de 'nodo' y 'diagnostico': --simulado (ensayo en laptop), --pantalla (nodo con interfaz gráfica).
# Para usar otra configuración (p. ej. la del servidor del Equipo 3): CONFIG=config/raspberry-unica.toml
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
cd "$RAIZ"
CONFIG="${CONFIG:-config/prueba-raspberry.toml}"
CERTS="certs/prueba"
REGISTROS="pruebas"
PY="python3"
[[ -x .venv/bin/python ]] && PY="$RAIZ/.venv/bin/python"
FECHA="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$REGISTROS"

preparar() {
  if [[ ! -f "$CERTS/ca.pem" || ! -f "$CERTS/servidor-central.pem" ]]; then
    echo "Generando certificados de prueba en $CERTS/ ..."
    ./despliegue/generar_certificados.sh "$CERTS" >/dev/null
  fi
  echo "Certificados de prueba listos en $CERTS/ (CA + servidor para 127.0.0.1)."
}

# tee que no se cierra con Ctrl+C: así el programa termina de cerrar las puertas
# (servos a 0°, GPIO liberados) y esos últimos mensajes también quedan en el registro.
registrar() { trap '' INT; tee "$@"; }

ayuda() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; }

accion="${1:-ayuda}"
[[ $# -gt 0 ]] && shift

case "$accion" in
  preparar)
    preparar ;;
  servidor)
    preparar
    echo "Registro: $REGISTROS/servidor-$FECHA.log"
    echo "Página del simulado: https://<IP de la Raspberry>:8443/  (o ./despliegue/pruebas_raspberry.sh bitacora)"
    "$PY" -u servidor_simulado/servidor.py --host 0.0.0.0 --puerto 8443 --exigir-token \
      --cert "$CERTS/servidor-central.pem" --key "$CERTS/servidor-central.key" \
      2>&1 | registrar "$REGISTROS/servidor-$FECHA.log" ;;
  nodo)
    preparar
    opciones=(--solo-botones)
    for a in "$@"; do
      case "$a" in
        --pantalla) opciones=() ;;
        --simulado) opciones+=(--simulado) ;;
        *) opciones+=("$a") ;;
      esac
    done
    echo "Configuración: $CONFIG"
    echo "Registro: $REGISTROS/nodo-$FECHA.log  (Ctrl+C para terminar)"
    cd src
    "$PY" -u Main_code.py "${opciones[@]}" --config "../$CONFIG" 2>&1 | registrar "../$REGISTROS/nodo-$FECHA.log" ;;
  diagnostico)
    prueba="todo"
    opciones=()
    for a in "$@"; do
      case "$a" in
        --*) opciones+=("$a") ;;
        *) prueba="$a" ;;
      esac
    done
    "$PY" -u diagnostico/probar.py "$prueba" --config "$CONFIG" "${opciones[@]}" 2>&1 \
      | registrar "$REGISTROS/diagnostico-$prueba-$FECHA.log" ;;
  contrato)
    "$PY" -u diagnostico/probar.py contrato --config "$CONFIG" "$@" 2>&1 \
      | registrar "$REGISTROS/contrato-$FECHA.log" ;;
  bitacora)
    "$PY" servidor_simulado/control.py bitacora "$@" 2>&1 | registrar -a "$REGISTROS/bitacora-$FECHA.log" ;;
  caida)
    "$PY" servidor_simulado/control.py caida "${1:-60}" ;;
  app)
    "$PY" servidor_simulado/control.py app "$@" ;;
  empaquetar)
    destino="pruebas-raspberry-$FECHA.zip"
    "$PY" - "$REGISTROS" "$destino" <<'EOF'
import sys, zipfile, pathlib
origen, destino = pathlib.Path(sys.argv[1]), sys.argv[2]
archivos = sorted(p for p in origen.rglob("*") if p.is_file())
with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
    for p in archivos:
        z.write(p, p.as_posix())
print(f"{destino}: {len(archivos)} archivos. Mándenlo al Equipo 2 junto con la tabla de resultados.")
EOF
    ;;
  limpiar)
    rm -rf datos/prueba
    echo "Caché y bandeja de prueba borradas (datos/prueba). Los registros en $REGISTROS/ se conservan." ;;
  ayuda|-h|--help)
    ayuda ;;
  *)
    echo "Acción desconocida: $accion" >&2; ayuda; exit 2 ;;
esac
