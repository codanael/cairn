# Project check image: the gates of `make check` (docs lint, ruff, mypy --strict,
# pytest, the Angular lint, unit tests and build) and a PostgreSQL 18 for tests that need a database.
#
# The Python base is the -builder variant: the runtime one has no shell for RUN.
# Every base is a Red Hat hardened image (ADR 0005), pulled through the internal
# mirror of that registry. Tool versions come from ci/requirements.txt,
# exported from uv.lock.
FROM registry.access.redhat.com/hi/postgresql:18 AS pg

FROM registry.access.redhat.com/hi/nodejs:24-builder AS node

FROM registry.access.redhat.com/hi/python:3.14-builder
# Node.js and npm for the Angular UI (ui/), copied from the hardened Node.js builder the same way as PostgreSQL.
COPY --from=node /usr/bin/node-24 /usr/bin/node
COPY --from=node /usr/lib64/libnode.so.137* /usr/lib64/libuv.so.1* /usr/lib64/libcares.so.2* /usr/lib64/
COPY --from=node /usr/lib/node_modules /usr/lib/node_modules
# PostgreSQL server, copied into its own prefix so the Python image's /usr is untouched and the
# check run needs no network. The layout (bin, lib64/pgsql, share/pgsql) matches the original, so
# PostgreSQL finds its files relative to its binary; the shared libraries it links to are found
# through LD_LIBRARY_PATH.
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
    PATH=${PG_HOME}/bin:${PATH}

USER 0
# `make check` runs `make check-native` here; it needs bash, make and git.
# More retries and a minimum speed, so a slow packages.redhat.com retries instead of hanging.
RUN dnf install -y --setopt=install_weak_deps=False --setopt=retries=10 --setopt=timeout=60 --setopt=minrate=10k make git-core bash diffutils findutils && dnf clean all
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Headless Chromium for the end-to-end UI tests (tests/test_e2e_ui.py, docs/e2e-ui-test-plan.md), downloaded here
# because the check run has no network. Its system libraries are named by soname, so the list holds on every RHEL
# release; the last line fails the build if one is still missing. The download host is configurable for an internal
# mirror: `--build-arg PLAYWRIGHT_DOWNLOAD_HOST=https://playwright.example.internal`.
ARG PLAYWRIGHT_DOWNLOAD_HOST
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers
RUN dnf install -y --setopt=install_weak_deps=False --setopt=retries=10 --setopt=timeout=60 --setopt=minrate=10k \
        'libglib-2.0.so.0()(64bit)' 'libnss3.so()(64bit)' 'libnspr4.so()(64bit)' 'libatk-1.0.so.0()(64bit)' \
        'libatk-bridge-2.0.so.0()(64bit)' 'libatspi.so.0()(64bit)' 'libdbus-1.so.3()(64bit)' 'libX11.so.6()(64bit)' \
        'libXcomposite.so.1()(64bit)' 'libXdamage.so.1()(64bit)' 'libXext.so.6()(64bit)' 'libXfixes.so.3()(64bit)' \
        'libXrandr.so.2()(64bit)' 'libgbm.so.1()(64bit)' 'libexpat.so.1()(64bit)' 'libxcb.so.1()(64bit)' \
        'libxkbcommon.so.0()(64bit)' 'libudev.so.1()(64bit)' 'libasound.so.2()(64bit)' \
    && dnf clean all \
    && python3 -m playwright install chromium-headless-shell \
    && chmod -R a+rX /opt/pw-browsers \
    && libs="$(ldd /opt/pw-browsers/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell)" \
    && ! printf '%s\n' "$libs" | grep 'not found'

# The UI's npm packages, installed once here because the check run has no network. ui-package*.json are copies
# of ui/package.json and ui/package-lock.json (a test fails when they differ). The npm registry is configurable
# for an internal mirror: `--build-arg npm_config_registry=https://npm.example.internal/`.
ARG npm_config_registry
COPY ui-package.json /opt/ui-deps/package.json
COPY ui-package-lock.json /opt/ui-deps/package-lock.json
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/bin/npx \
    && cd /opt/ui-deps && npm ci --no-audit --no-fund && chmod -R a+rX /opt/ui-deps

# initdb needs the running uid to have a passwd entry; the check run uses the
# host uid, so the entrypoint adds one.
COPY entrypoint.py /usr/local/bin/entrypoint.py
RUN chmod 0666 /etc/passwd
ENV CAIRN_CHECK_IMAGE=1 \
    UI_DEPS=/opt/ui-deps/node_modules \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider" \
    MYPY_CACHE_DIR=/tmp/mypy_cache \
    RUFF_CACHE_DIR=/tmp/ruff_cache
ENTRYPOINT ["python3", "/usr/local/bin/entrypoint.py"]
