# Project check image: the gates of `make check` (docs lint, ruff, mypy --strict,
# pytest) and a PostgreSQL 18 for tests that need a database.
#
# Every base is a Red Hat hardened image (ADR 0005), pulled through the internal
# mirror of that registry. Tool versions come from ci/requirements.txt,
# exported from uv.lock.
FROM images.redhat.com/hummingbird/postgresql:18 AS pg

FROM images.redhat.com/hummingbird/python:3.14
# PostgreSQL server and client, copied whole so the check run needs no network.
ARG PG_HOME=/usr/pgsql-18
COPY --from=pg ${PG_HOME} ${PG_HOME}
ENV PG_BIN=${PG_HOME}/bin \
    PATH=${PG_HOME}/bin:${PATH}

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# initdb needs the running uid to have a passwd entry; the check run uses the
# host uid, so the entrypoint adds one.
COPY entrypoint.py /usr/local/bin/entrypoint.py
RUN chmod 0666 /etc/passwd
ENV CAIRN_CHECK_IMAGE=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider" \
    MYPY_CACHE_DIR=/tmp/mypy_cache \
    RUFF_CACHE_DIR=/tmp/ruff_cache
ENTRYPOINT ["python3", "/usr/local/bin/entrypoint.py"]
