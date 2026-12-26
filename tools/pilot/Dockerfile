# Pilot on a real project: Healthchecks, https://github.com/healthchecks/healthchecks (BSD-3-Clause). Not part of the product.
#   docker build -f tools/pilot/Dockerfile -t rollbackproof-pilot tools/pilot
FROM rollbackproof-dev:3.12 AS source
USER root
# The oldest releases compile psycopg2 and pycurl.
RUN apt-get update -q && apt-get install -qy --no-install-recommends gcc libc6-dev libpq-dev libcurl4-openssl-dev libssl-dev \
 && rm -rf /var/lib/apt/lists/*
RUN git clone -q --bare https://github.com/healthchecks/healthchecks.git /pilot/healthchecks.git
# Installs one release with the requirements that the release itself pins.
RUN printf '%s\n' 'set -eu' 'git -C /pilot/healthchecks.git show "$1:requirements.txt" >/tmp/requirements.txt' \
 'python -m venv "/pilot/envs/$1"' '"/pilot/envs/$1/bin/pip" install -q -r /tmp/requirements.txt' \
 '"/pilot/envs/$1/bin/python" -c "import django, pycurl, fido2"' >/pilot/install.sh

FROM source AS v3-4
RUN sh /pilot/install.sh v3.4
FROM source AS v3-5
RUN sh /pilot/install.sh v3.5
FROM source AS v3-12
RUN sh /pilot/install.sh v3.12
FROM source AS v3-13
RUN sh /pilot/install.sh v3.13
FROM source AS v4-0
RUN sh /pilot/install.sh v4.0
FROM source AS v4-1
RUN sh /pilot/install.sh v4.1
FROM source AS v5-0-3
RUN sh /pilot/install.sh v5.0.3
FROM source AS v5-1
RUN sh /pilot/install.sh v5.1

FROM source
COPY --from=v3-4 /pilot/envs/v3.4 /pilot/envs/v3.4
COPY --from=v3-5 /pilot/envs/v3.5 /pilot/envs/v3.5
COPY --from=v3-12 /pilot/envs/v3.12 /pilot/envs/v3.12
COPY --from=v3-13 /pilot/envs/v3.13 /pilot/envs/v3.13
COPY --from=v4-0 /pilot/envs/v4.0 /pilot/envs/v4.0
COPY --from=v4-1 /pilot/envs/v4.1 /pilot/envs/v4.1
COPY --from=v5-0-3 /pilot/envs/v5.0.3 /pilot/envs/v5.0.3
COPY --from=v5-1 /pilot/envs/v5.1 /pilot/envs/v5.1
USER dev
