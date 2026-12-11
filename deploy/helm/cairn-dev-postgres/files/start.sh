#!/bin/sh
# Start the throwaway PostgreSQL in the unchanged Red Hat hardened image (hi/postgresql). Mounted from a ConfigMap.
#
# On the first start (empty data directory) it creates the cluster, a password-protected user and a database. Then it
# runs PostgreSQL in the foreground (extra arguments go to postgres). Settings come from the environment:
#   POSTGRES_PASSWORD  required
#   POSTGRES_USER      default "cairn"
#   POSTGRES_DB        default "cairn"
#   PGDATA             data directory
set -eu
: "${POSTGRES_PASSWORD:?start: POSTGRES_PASSWORD is required}"
: "${PGDATA:?start: PGDATA is required}"
user="${POSTGRES_USER:-cairn}"
db="${POSTGRES_DB:-cairn}"

# A data folder we cannot reach looks empty: stop here, so the error names the cause instead of initdb failing.
parent="${PGDATA%/*}"
if [ ! -w "$parent" ] || [ ! -x "$parent" ] || { [ -e "$PGDATA" ] && [ ! -x "$PGDATA" ]; }; then
	echo "start: error: uid $(id -u) cannot use $PGDATA (check the volume's mount path and owner)" >&2
	exit 1
fi
if [ ! -s "$PGDATA/PG_VERSION" ]; then
	# initdb needs a passwd entry for the running uid. OpenShift picks an arbitrary uid: add one when we can.
	if ! id -un >/dev/null 2>&1; then
		if [ -w /etc/passwd ]; then
			echo "postgres:x:$(id -u):$(id -g)::/tmp:/sbin/nologin" >>/etc/passwd
		else
			echo "start: warning: no passwd entry for uid $(id -u) and /etc/passwd is read-only; initdb may fail" >&2
		fi
	fi
	echo "start: creating a new cluster in $PGDATA"
	pwfile="/tmp/pgpass.$$"
	(
		umask 077
		printf '%s' "$POSTGRES_PASSWORD" >"$pwfile"
	)
	initdb -D "$PGDATA" -U "$user" --pwfile="$pwfile" -E UTF8 --auth-local=scram-sha-256 --auth-host=scram-sha-256
	rm -f "$pwfile"
	printf 'host all all 0.0.0.0/0 scram-sha-256\nhost all all ::/0 scram-sha-256\n' >>"$PGDATA/pg_hba.conf"
	if [ "$db" != postgres ]; then
		# Single-user mode: no server, no socket, no password needed to create the database.
		printf 'CREATE DATABASE "%s" OWNER "%s";\n' "$db" "$user" | postgres --single -D "$PGDATA" postgres >/dev/null
	fi
fi
# Kubernetes may add group rights to the volume when it mounts it (fsGroup); PostgreSQL refuses to start unless the
# data directory is 0700 or 0750.
chmod 0700 "$PGDATA"
exec postgres -D "$PGDATA" -c 'listen_addresses=*' -c unix_socket_directories=/tmp "$@"
