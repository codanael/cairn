#!/bin/sh
# Start one Samba Active Directory domain controller for the lab: provision the domain once (the state lives in an
# emptyDir, so every start of the pod is a fresh, deterministic domain), then serve LDAP and LDAPS in the foreground.
# The TLS certificate of LDAPS is mounted at /tls (the lab CA signs it; lab/ca.sh makes it).
set -e

: "${LAB_REALM:?LAB_REALM is not set}"
: "${LAB_DOMAIN:?LAB_DOMAIN is not set}"
: "${LAB_AD_PASSWORD:?LAB_AD_PASSWORD is not set}"

SMB_CONF=/etc/samba/smb.conf
SMB_CONF_KEPT=/var/lib/samba/smb.conf.provisioned

# Provision first: it creates /etc/samba/smb.conf, which the patch below needs. The file the package ships says
# "server role = auto", which provision rejects against --server-role=dc. Provision loads the configfile before it
# writes its own, so a fresh start replaces the shipped file with an empty one.
if [ ! -f /var/lib/samba/private/sam.ldb ]; then
	rm -f "$SMB_CONF"
	: >"$SMB_CONF"
	samba-tool domain provision \
		--server-role=dc --dns-backend=SAMBA_INTERNAL \
		--realm="$LAB_REALM" --domain="$LAB_DOMAIN" \
		--adminpass="$LAB_AD_PASSWORD" \
		--configfile="$SMB_CONF"
	cp "$SMB_CONF" "$SMB_CONF_KEPT"
else
	# The container restarted in the same pod: the domain is in the emptyDir, but /etc is new.
	cp "$SMB_CONF_KEPT" "$SMB_CONF"
fi

# The KDC of the domain (krb5kdc, started by samba with the DC) refuses to run without a default realm, and the
# package ships a krb5.conf without one. One pod, one realm: the KDC is the pod itself. Written on every start, not
# only with the provisioning: a start that finds an existing domain still needs it.
LAB_REALM_LOWER=$(printf %s "$LAB_REALM" | tr '[:upper:]' '[:lower:]')
cat >/etc/krb5.conf <<EOF
[libdefaults]
	default_realm = $LAB_REALM
	dns_lookup_realm = false
	dns_lookup_kdc = false
	udp_preference_limit = 1
	clockskew = 300

[realms]
	$LAB_REALM = {
		kdc = 127.0.0.1
		admin_server = 127.0.0.1
	}

[domain_realm]
	.$LAB_REALM_LOWER = $LAB_REALM
	$LAB_REALM_LOWER = $LAB_REALM
EOF

# The LDAPS certificate, its key and the lab CA are mounted read-only at /tls (a secret volume cannot be written).
# Samba rewrites the TLS files it is handed — it enforces 0600 on the key and regenerates what it cannot read — so it
# needs them in a directory it can write: copy them there, tighten the key, and point the config at the copies. The CA
# file is not optional either: ldapsrv refuses to start without one it can read. The simple bind over TLS lets the
# connector bind with the password of the source.
LAB_TLS_DIR=/var/lib/samba/lab-tls
mkdir -p "$LAB_TLS_DIR"
cp /tls/tls.crt /tls/tls.key /tls/ca.pem "$LAB_TLS_DIR/"
chmod 600 "$LAB_TLS_DIR/tls.key"
sed -i "/^\[global\]/a\\
	tls cert file = $LAB_TLS_DIR/tls.crt\\
	tls key file = $LAB_TLS_DIR/tls.key\\
	tls ca file = $LAB_TLS_DIR/ca.pem\\
	ldap server require strong auth = no" "$SMB_CONF"

# LDAP and LDAPS answer on 389 and 636; the connector of Cairn uses 636 with the lab CA. The daemon logs to its own
# file, not to stdout, so a failed start would be a silent exit 1: dump the log when it dies, and pass signals on.
samba --foreground --no-process-group --configfile="$SMB_CONF" &
samba_pid=$!
trap 'kill -TERM "$samba_pid" 2>/dev/null || true' TERM INT
# "wait" failing under "set -e" would end the script before the dump below, so capture the status with ||.
rc=0
wait "$samba_pid" || rc=$?
if [ "$rc" -ne 0 ]; then
	echo "samba exited with $rc; the last lines of its log:" >&2
	tail -n 30 /var/log/samba/log.samba >&2 2>/dev/null || true
fi
exit "$rc"
