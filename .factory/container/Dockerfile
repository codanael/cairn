# Default check image for the factory kit: shell, YAML and Markdown linters
# plus pytest. Projects with their own toolchain point FACTORY_DOCKERFILE at
# their own Dockerfile (it can start FROM this one).
#
# BASE_IMAGE is pinned by digest. Override it with FACTORY_BASE_IMAGE to pull
# the same digest from an internal registry mirror.
# The full (non-slim) image already ships bash, make and git.
ARG BASE_IMAGE=docker.io/library/python:3.13-bookworm@sha256:ee1a30c36c5cf43df939eb664489fb167e1bbe07cd884ea694054f6aff4dd9d9
FROM ${BASE_IMAGE}

COPY requirements.txt /tmp/factory-requirements.txt
# extra_ca is an optional build secret (FACTORY_EXTRA_CA) for TLS-intercepting proxies.
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
    pip install --no-cache-dir --root-user-action=ignore -r /tmp/factory-requirements.txt \
    && rm /tmp/factory-requirements.txt

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider"
