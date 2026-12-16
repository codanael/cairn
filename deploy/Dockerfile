# Cairn API image (ADR 0002, ADR 0005). Build from the repository root:
#   docker build -f deploy/Dockerfile -t cairn-api .
#
# Run it with a read-only root filesystem, as OpenShift's restricted policy expects:
#   docker run --read-only --cap-drop ALL -e CAIRN_DATABASE_URL=... -e CAIRN_AUTH_MODE=oidc
#     -e CAIRN_OIDC_ISSUER=https://sso.example.org/realms/cairn -e CAIRN_OIDC_AUDIENCE=cairn cairn-api
# The API does not start without CAIRN_AUTH_MODE (oidc, or open for no sign-in: ADR 0011).
# The service writes nothing to disk (bytecode writing is off, no temp files, no state).
# Migrations run from the same image as a one-off job: `python -m cairn.migrate`.
# The runtime base has no shell, so dependencies are installed in the builder stage and copied over.
FROM registry.access.redhat.com/hi/python:3.14-builder@sha256:07f583d4bc8fe8da33fe6a102b8a1e79c4d414ab86e535600500233997f3b3ba AS build
COPY deploy/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore --require-hashes --target /tmp/deps -r /tmp/requirements.txt

# The web UI is built here and only its static files are copied over: the runtime image has no Node.js.
# The npm registry is configurable for an internal mirror: --build-arg npm_config_registry=https://npm.example.internal/
FROM registry.access.redhat.com/hi/nodejs:26-builder@sha256:7fdc332e59e97be8650fe1c8bc472da9033bba5068981befc8614e9d7b318587 AS ui
ARG npm_config_registry
USER 0
WORKDIR /build
COPY ui/package.json ui/package-lock.json /build/ui/
RUN cd ui && npm ci --no-audit --no-fund
COPY ui/ /build/ui/
RUN cd ui && npm run build

FROM registry.access.redhat.com/hi/python:3.14@sha256:582faaa33278353a411a5123f77ae9324cda84333b1073f8de5e72a2f9ec54cd
COPY --from=build /tmp/deps /deps
WORKDIR /app
COPY src/ /app/src/
COPY --from=ui /build/ui/dist/ui/browser /app/ui
ENV CAIRN_UI_DIR=/app/ui \
    PYTHONPATH=/app/src:/deps \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Non-root. OpenShift runs the pod with an arbitrary uid of group 0, so nothing here may depend on this uid.
USER 10001:0
EXPOSE 8080
ENTRYPOINT ["python3", "-m", "uvicorn", "--factory", "cairn.main:create_app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--no-server-header"]
