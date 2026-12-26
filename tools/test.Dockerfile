# Development image for the test suite. It is not part of the product.
#   docker build -f tools/test.Dockerfile --build-arg PYTHON_VERSION=3.12 -t rollbackproof-dev:3.12 tools
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim-bookworm
RUN apt-get update -q && apt-get install -qy --no-install-recommends bubblewrap git strace postgresql postgresql-client procps \
 && rm -rf /var/lib/apt/lists/*
RUN python -m pip install -q --root-user-action=ignore pytest setuptools wheel ruff
# Two separate application environments, as on an operator's machine.
RUN python -m venv /opt/envs/base && /opt/envs/base/bin/pip install -q "Django==4.2.*" "psycopg[binary]==3.2.*" \
 && python -m venv /opt/envs/candidate && /opt/envs/candidate/bin/pip install -q "Django==5.2.*" "psycopg[binary]==3.2.*"
RUN python -m pip install -q --root-user-action=ignore pytest-xdist && useradd --create-home dev
ENV PYTHONDONTWRITEBYTECODE=1
USER dev
WORKDIR /src
