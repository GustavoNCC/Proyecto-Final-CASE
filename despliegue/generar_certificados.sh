#!/usr/bin/env bash
# Certificados del laboratorio para HTTPS en 8443 (acuerdo con el Equipo 3).
#
#   ./despliegue/generar_certificados.sh                       # en certs/
#   ./despliegue/generar_certificados.sh certs 192.168.10.10   # + IP del servidor en el certificado
#
# Genera:
#   ca.pem / ca.key                       CA del laboratorio (la key NO se copia a los nodos)
#   servidor-central.pem / .key           certificado del servidor (servidor-central.local [+ IP])
#   nodo-exterior.pem / .key              certificado cliente del nodo exterior (TLS mutuo)
#   nodo-interior.pem / .key              certificado cliente del nodo interior (TLS mutuo)
#   tokens.txt                            un token aleatorio por nodo
#
# Qué va a dónde:
#   Servidor (Equipo 3): servidor-central.pem/.key, ca.pem (para verificar a los nodos)
#                        y el hash de cada token.
#   Cada nodo:           ca.pem, su propio nodo-*.pem/.key y su token en config/nodo-*.toml.
set -euo pipefail

DESTINO="${1:-certs}"
IP_SERVIDOR="${2:-}"
DIAS=365
mkdir -p "$DESTINO"
cd "$DESTINO"

if [[ -f ca.key ]]; then
  echo "Ya existe $DESTINO/ca.key; se reutiliza la CA."
else
  openssl ecparam -name prime256v1 -genkey -noout -out ca.key
  openssl req -x509 -new -key ca.key -sha256 -days $DIAS -subj "/CN=Laboratorio Control de Acceso CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out ca.pem
fi

emitir() {  # nombre, uso (serverAuth|clientAuth), SAN
  local nombre="$1" uso="$2" san="$3"
  openssl ecparam -name prime256v1 -genkey -noout -out "$nombre.key"
  openssl req -new -key "$nombre.key" -subj "/CN=$nombre" -out "$nombre.csr"
  printf "subjectAltName=%s\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=%s\nauthorityKeyIdentifier=keyid\n" \
    "$san" "$uso" > "$nombre.ext"
  openssl x509 -req -in "$nombre.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -days $DIAS \
    -sha256 -extfile "$nombre.ext" -out "$nombre.pem" 2>/dev/null
  rm -f "$nombre.csr" "$nombre.ext"
  chmod 600 "$nombre.key"
}

SAN="DNS:servidor-central.local,DNS:localhost,IP:127.0.0.1"
[[ -n "$IP_SERVIDOR" ]] && SAN="$SAN,IP:$IP_SERVIDOR"
emitir servidor-central serverAuth "$SAN"
emitir nodo-exterior clientAuth "DNS:nodo-exterior.local"
emitir nodo-interior clientAuth "DNS:nodo-interior.local"
chmod 600 ca.key

{
  echo "nodo-exterior $(openssl rand -hex 24)"
  echo "nodo-interior $(openssl rand -hex 24)"
} > tokens.txt
chmod 600 tokens.txt

echo "Listo en $(pwd):"
ls -1
echo
echo "Comprobar: openssl verify -CAfile ca.pem servidor-central.pem nodo-exterior.pem nodo-interior.pem"
