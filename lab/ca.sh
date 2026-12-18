#!/usr/bin/env bash
# The lab CA and the TLS certificates of the simulators, generated per lab run into lab/.ca (never committed).
# Every connector checks TLS strictly, so the lab needs a CA of its own; the certificates name the in-cluster DNS
# names of the simulators.
set -euo pipefail
# shellcheck source=lab/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

lab_need openssl
rm -rf "$LAB_CA_DIR"
mkdir -p "$LAB_CA_DIR"

# The CA.
openssl req -x509 -newkey rsa:2048 -nodes -days 30 \
	-keyout "$LAB_CA_DIR/ca.key" -out "$LAB_CA_DIR/ca.pem" \
	-subj "/CN=cairn-lab CA" \
	-addext "basicConstraints=critical,CA:TRUE" \
	-addext "keyUsage=critical,keyCertSign,cRLSign" >/dev/null 2>&1

# One server certificate per simulator: the in-cluster DNS names the connectors use, plus the short names.
lab_cert() {
	local name="$1"
	shift
	local sans=() alt
	for dns in "$@"; do
		sans+=("DNS:$dns")
	done
	alt="$(
		IFS=,
		echo "${sans[*]}"
	)"
	openssl req -newkey rsa:2048 -nodes -keyout "$LAB_CA_DIR/$name.key" -out "$LAB_CA_DIR/$name.csr" \
		-subj "/CN=$name" >/dev/null 2>&1
	openssl x509 -req -in "$LAB_CA_DIR/$name.csr" -CA "$LAB_CA_DIR/ca.pem" -CAkey "$LAB_CA_DIR/ca.key" \
		-days 30 -out "$LAB_CA_DIR/$name.crt" \
		-extfile <(printf "subjectAltName=%s\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n" "$alt")
	rm -f "$LAB_CA_DIR/$name.csr"
}

lab_cert samba-ad samba-ad samba-ad."$LAB_NAMESPACE" samba-ad."$LAB_NAMESPACE".svc samba-ad."$LAB_NAMESPACE".svc.cluster.local
lab_cert vcsim vcsim vcsim."$LAB_NAMESPACE".svc vcsim."$LAB_NAMESPACE".svc.cluster.local

echo "lab: the CA and the certificates are in $LAB_CA_DIR (generated per run, never committed)"
