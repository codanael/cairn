# Project check image: the gates of `make check` (docs lint, ruff, mypy --strict,
# pytest, the Angular lint, unit tests and build) and a PostgreSQL 18 for tests that need a database.
#
# The Python base is the -builder variant: the runtime one has no shell for RUN.
# Every base is a Red Hat hardened image (ADR 0005), pulled through the internal
# mirror of that registry. Tool versions come from ci/requirements.txt,
# exported from uv.lock.
FROM registry.access.redhat.com/hi/postgresql:18@sha256:1e45dbeb53f70df33ebec5f497ecd130a508c0a6c93ebd892ee38c87ab259670 AS pg

FROM registry.access.redhat.com/hi/nodejs:26-builder@sha256:e9dea59cef67bab42df338cd975ab0a669fda420529b3af6b635e9b67925f299 AS node
# The binary is named after the major (/usr/bin/node-24) and libnode after its ABI: copy them under fixed names,
# so a new Node.js major needs no change below.
USER 0
RUN mkdir -p /tmp/node/bin /tmp/node/lib64 \
    && cp /usr/bin/node-[0-9]* /tmp/node/bin/node \
    && cp -P /usr/lib64/libnode.so.* /usr/lib64/libuv.so.1* /usr/lib64/libcares.so.2* /tmp/node/lib64/

# vcsim, the vCenter simulator of govmomi (Apache-2.0), for tests/test_recon_vcenter.py (approved by the owner on
# 2026-12-10, ADR 0041). Built here from the source of the govmomi release v0.56.2 (tag commit 10a792c), because the
# check run has no network. Every download is checked: the Go toolchain and the two source archives against the pinned
# SHA-256 below (fetch_checked.py), the Go modules they need by Go itself against the go.sum of vcsim and the checksum
# database, and the binary against its pinned SHA-256 (the build is reproducible). Only the binary is copied over.
# The Go module proxy is configurable for an internal mirror: --build-arg GOPROXY=https://goproxy.example.internal
FROM registry.access.redhat.com/hi/python:3.14-builder@sha256:b2e7c52d6914b41a39e38666687c3cc91dbf962f13e75f798e6d95ac302d1c5f AS vcsim
ARG GOPROXY=https://proxy.golang.org
ARG GO_TOOLCHAIN=v0.0.1-go1.26.12.linux-amd64
ARG GO_TOOLCHAIN_SHA256=b4dfe500903d8957b1fe31e1aafe907dca15443ade3e95219005614fda43c386
ARG GOVMOMI_VERSION=v0.56.2
ARG GOVMOMI_SHA256=195de21afbe5a372c5afedcc59fef87cec96d07e9564cecf50e037fa31d079d4
ARG VCSIM_VERSION=v0.0.0-20261026192846-10a792caabf0
ARG VCSIM_SHA256=530058aab2f7cd6640ee81f5f9a4977dd31d51ce4e71780ae0d9f0f4ed98a8ff
ARG VCSIM_BINARY_SHA256=58dc46a3c49ac8d0e5549438d7665b89ccfcbc36ff5289365a36e0cb658f6c0a
COPY fetch_checked.py /tmp/fetch_checked.py
RUN set -eu; cd /tmp \
    && python3 -I fetch_checked.py "${GOPROXY}/golang.org/toolchain/@v/${GO_TOOLCHAIN}.zip" "${GO_TOOLCHAIN_SHA256}" go.zip \
    && python3 -I fetch_checked.py "${GOPROXY}/github.com/vmware/govmomi/@v/${GOVMOMI_VERSION}.zip" "${GOVMOMI_SHA256}" govmomi.zip \
    && python3 -I fetch_checked.py "${GOPROXY}/github.com/vmware/govmomi/vcsim/@v/${VCSIM_VERSION}.zip" "${VCSIM_SHA256}" vcsim.zip \
    && python3 -I -m zipfile -e go.zip x && python3 -I -m zipfile -e govmomi.zip x && python3 -I -m zipfile -e vcsim.zip x \
    && GOROOT_DIR="/tmp/x/golang.org/toolchain@${GO_TOOLCHAIN}" \
    && chmod +x "${GOROOT_DIR}"/bin/* "${GOROOT_DIR}"/pkg/tool/linux_amd64/* \
    && mv "x/github.com/vmware/govmomi@${GOVMOMI_VERSION}" /tmp/govmomi \
    && mv "x/github.com/vmware/govmomi/vcsim@${VCSIM_VERSION}" /tmp/govmomi/vcsim \
    && cd /tmp/govmomi/vcsim \
    && GOTOOLCHAIN=local GOFLAGS=-mod=readonly GOSUMDB=sum.golang.org CGO_ENABLED=0 GOPATH=/tmp/gopath GOCACHE=/tmp/gocache \
       "${GOROOT_DIR}/bin/go" build -trimpath -o /tmp/vcsim . \
    && echo "${VCSIM_BINARY_SHA256}  /tmp/vcsim" | sha256sum -c -

# Helm (Apache-2.0), for the chart tests in tests/test_keycloak_deploy.py (owner, 2026-12-18: "add helm check to ci").
# The official release binary, not a build from source: the check run has no network, and a build would add a Go
# toolchain download and a long compile for a tool that only renders text. The archive is checked against the pinned
# SHA-256 (fetch_checked.py), and the binary is the one the deploy installs (deploy/cd/lib.sh, same version).
# The download address is configurable for an internal mirror: --build-arg HELM_BASE_URL=https://helm.example.internal
FROM registry.access.redhat.com/hi/python:3.14-builder@sha256:b2e7c52d6914b41a39e38666687c3cc91dbf962f13e75f798e6d95ac302d1c5f AS helm
ARG HELM_BASE_URL=https://get.helm.sh
ARG HELM_VERSION=v4.3.3
ARG HELM_SHA256=6cdf79e68da335e67f615c89c9ff090ff4733dbfef5ee8fd5f93ffbdd7460656
COPY fetch_checked.py /tmp/fetch_checked.py
RUN set -eu; cd /tmp \
    && python3 -I fetch_checked.py "${HELM_BASE_URL}/helm-${HELM_VERSION}-linux-amd64.tar.gz" "${HELM_SHA256}" helm.tgz \
    && python3 -I -m tarfile -e helm.tgz x \
    && mv x/linux-amd64/helm /tmp/helm && chmod +x /tmp/helm

FROM registry.access.redhat.com/hi/python:3.14-builder@sha256:b2e7c52d6914b41a39e38666687c3cc91dbf962f13e75f798e6d95ac302d1c5f
# Node.js and npm for the Angular UI (ui/), copied from the hardened Node.js builder the same way as PostgreSQL.
COPY --from=node /tmp/node/bin/node /usr/bin/node
COPY --from=node /tmp/node/lib64/ /usr/lib64/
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
# vcsim (see the stage above): tests/test_recon_vcenter.py fails without it here.
COPY --from=vcsim /tmp/vcsim /usr/local/bin/vcsim
# Helm (see the stage above): the chart tests fail without it here.
COPY --from=helm /tmp/helm /usr/local/bin/helm
ENV PG_BIN=${PG_HOME}/bin \
    LD_LIBRARY_PATH=${PG_HOME}/lib64 \
    PATH=${PG_HOME}/bin:${PATH}

USER 0
# `make check` runs `make check-native` here; it needs bash, make and git. libatomic is for the Node.js runtime
# bundled in the playwright package, which ci/e2e uses to drive a remote browser.
# More retries and a minimum speed, so a slow packages.redhat.com retries instead of hanging.
RUN dnf install -y --setopt=install_weak_deps=False --setopt=retries=10 --setopt=timeout=60 --setopt=minrate=10k make git-core bash diffutils findutils libatomic && dnf clean all
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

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
