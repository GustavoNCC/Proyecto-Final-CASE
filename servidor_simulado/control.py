"""Control del servidor central simulado desde la terminal (sin navegador).

    python3 servidor_simulado/control.py bitacora [--ultimos 20]
    python3 servidor_simulado/control.py caida 60
    python3 servidor_simulado/control.py app 1111 INTERIOR

Por omisión habla con https://127.0.0.1:8443 usando certs/prueba/ca.pem, que es
como lo deja ./despliegue/pruebas_raspberry.sh servidor. Lo mismo se puede
hacer desde el navegador en la página principal del simulado.
"""
import argparse
import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def pedir(url, ca, metodo="GET", cuerpo=None):
    contexto = None
    if url.startswith("https://"):
        contexto = ssl.create_default_context(cafile=str(ca))
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    solicitud = urllib.request.Request(url, data=datos, method=metodo,
                                       headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(solicitud, timeout=5, context=contexto) as respuesta:
        return json.loads(respuesta.read() or b"{}")


def main():
    p = argparse.ArgumentParser(description="Control del servidor central simulado")
    p.add_argument("--url", default="https://127.0.0.1:8443")
    p.add_argument("--ca", default=str(RAIZ / "certs" / "prueba" / "ca.pem"))
    sub = p.add_subparsers(dest="accion", required=True)
    b = sub.add_parser("bitacora", help="lo que ha llegado al servidor (lo más reciente arriba)")
    b.add_argument("--ultimos", type=int, default=20)
    c = sub.add_parser("caida", help="el servidor deja de responder N segundos (503)")
    c.add_argument("segundos", type=float)
    a = sub.add_parser("app", help="orden de apertura de la app móvil para una puerta")
    a.add_argument("identificador")
    a.add_argument("puerta", choices=["EXTERIOR", "INTERIOR"])
    args = p.parse_args()
    base = args.url.rstrip("/")
    try:
        if args.accion == "bitacora":
            filas = pedir(f"{base}/simulador/bitacora", args.ca)[:args.ultimos]
            if not filas:
                print("(la bitácora está vacía)")
            print(f"{'Hora (UTC)':<22} {'Puerta':<9} {'Método':<8} {'Resultado':<18} "
                  f"{'Usuario':<8} Origen")
            for f in filas:
                print(f"{f['occurredAt'] or '':<22} {f['door'] or '':<9} {f['accessMethod'] or '':<8} "
                      f"{f['result'] or '':<18} {f['identifier'] or '—':<8} {f['origen'] or ''}")
        elif args.accion == "caida":
            pedir(f"{base}/simulador/caida", args.ca, "POST", {"segundos": args.segundos})
            print(f"Servidor en caída simulada por {args.segundos:g} s (responde 503).")
        else:
            r = pedir(f"{base}/simulador/app", args.ca, "POST",
                      {"identifier": args.identificador, "door": args.puerta})
            print(json.dumps(r, ensure_ascii=False))
    except (urllib.error.URLError, OSError) as error:
        print(f"No se pudo hablar con el servidor simulado en {base}: {error}\n"
              "¿Está corriendo './despliegue/pruebas_raspberry.sh servidor'?", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
