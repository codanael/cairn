# Throwaway PostgreSQL 18 for prototype environments (the OpenShift sandbox). NOT for production:
# production uses an external PostgreSQL that Cairn does not run (ADR 0002). Build from the repository root:
#   docker build -f deploy/dev-postgres/Dockerfile -t cairn-dev-postgres .
#
# Same layout as ci/Dockerfile: the PostgreSQL binaries come from the hardened PostgreSQL image, and a small
# Python entrypoint does the first-start setup, so we depend on no undocumented entrypoint of that image.
FROM registry.access.redhat.com/hi/postgresql:18 AS pg

FROM registry.access.redhat.com/hi/python:3.14-builder
ARG PG_HOME=/opt/pg
COPY --from=pg /usr/bin/postgres /usr/bin/initdb /usr/bin/pg_ctl /usr/bin/pg_isready /usr/bin/psql ${PG_HOME}/bin/
COPY --from=pg /usr/lib64/pgsql ${PG_HOME}/lib64/pgsql
COPY --from=pg /usr/share/pgsql ${PG_HOME}/share/pgsql
COPY --from=pg \
    /usr/lib64/libpq.so.private18-5* /usr/lib64/libaudit.so.1* /usr/lib64/libcap-ng.so.0* \
    /usr/lib64/libcom_err.so.2* /usr/lib64/libcrypto.so.3* /usr/lib64/libeconf.so.0* \
    /usr/lib64/libevent-2.1.so.7* /usr/lib64/libgssapi_krb5.so.2* /usr/lib64/libicu*.so.78* \
    /usr/lib64/libk5crypto.so.3* /usr/lib64/libkeyutils.so.1* /usr/lib64/libkrb5.so.3* \
    /usr/lib64/libkrb5support.so.0* /usr/lib64/liblber.so.2* /usr/lib64/libldap.so.2* \
    /usr/lib64/liblz4.so.1* /usr/lib64/libpam.so.0* /usr/lib64/libpcre2-8.so.0* \
    /usr/lib64/libsasl2.so.3* /usr/lib64/libselinux.so.1* /usr/lib64/libssl.so.3* \
    /usr/lib64/libsystemd.so.0* /usr/lib64/libxml2.so.16* /usr/lib64/libzstd.so.1* /usr/lib64/libreadline.so.8* /usr/lib64/libtinfo.so.6* \
    ${PG_HOME}/lib64/
ENV PG_BIN=${PG_HOME}/bin \
    LD_LIBRARY_PATH=${PG_HOME}/lib64 \
    PATH=${PG_HOME}/bin:${PATH} \
    PGDATA=/var/lib/pgsql/data/pgdata \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 0
# The base images are not pinned, and the library list above is by hand: a new PostgreSQL image that needs one
# more library would only fail in the cluster ("error while loading shared libraries", a pod that never gets
# ready). Fail the build instead.
RUN for b in postgres initdb pg_ctl pg_isready psql; do "$b" --version >/dev/null || exit 1; done \
    && if command -v ldd >/dev/null; then \
        ! ldd ${PG_HOME}/bin/* ${PG_HOME}/lib64/pgsql/ltree.so ${PG_HOME}/lib64/pgsql/pg_trgm.so | grep 'not found'; \
    fi
# initdb needs a passwd entry for the running uid. OpenShift picks an arbitrary uid (group 0), so the
# entrypoint adds one: /etc/passwd must be writable by group 0. The data directory is a volume.
RUN chmod 0664 /etc/passwd && chgrp 0 /etc/passwd \
    && mkdir -p /var/lib/pgsql/data && chgrp -R 0 /var/lib/pgsql && chmod -R g=u /var/lib/pgsql
COPY deploy/dev-postgres/entrypoint.py /usr/local/bin/entrypoint.py
USER 10001:0
EXPOSE 5432
# SIGTERM is a "smart" shutdown for PostgreSQL: it waits for every client (the API pool, the worker) to leave, so
# the pod is killed after its grace period and the next start must recover. SIGINT is a fast, clean shutdown.
STOPSIGNAL SIGINT
VOLUME /var/lib/pgsql/data
ENTRYPOINT ["python3", "/usr/local/bin/entrypoint.py"]
