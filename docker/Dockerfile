# Stage 0: Pin uv version
FROM ghcr.io/astral-sh/uv:0.13.16@sha256:492bbd8e3e2c99944a4c1d7b27710e89394d969552b744997797029223094c09 AS uv-dist

# Stage 1: Build Vue.js app
FROM node:26-slim@sha256:e6bedef217677b276c591795e169840edd9096dbf13f29df8ef8d1856b8820bc AS frontend-build

# Set the working directory to /tmp/frontend
WORKDIR /tmp/frontend

# Copy and install dependencies
COPY frontend/package*.json ./
RUN npm ci --prefer-offline --ignore-scripts

# Copy the frontend directory
COPY frontend ./

# Build the app
RUN npm run build

# Stage 2: Install requirements
FROM python:3.15-alpine@sha256:f45f653bdb4fe612ace86462b88f185fbcd54d2a000bff80be87fc09e1605732 AS requirements-stage

# Optional project extras baked into the image. Empty by default so the image
# stays lean for `local` deployments. Build with
# `--build-arg PYTHON_EXTRAS=distributed` to add the Redis / S3 dependencies
# required by REDIS_URL / STATE_URI / EVENTS_URI=redis://... and STORAGE_URI=s3://...
ARG PYTHON_EXTRAS=""

# Set the working directory
WORKDIR /tmp/backend

# Install uv
COPY --from=uv-dist /uv /uvx /usr/local/bin/

# Copy pyproject.toml and uv.lock files
COPY backend/pyproject.toml backend/uv.lock ./

# Export production dependencies to requirements.txt
RUN uv export --no-emit-project --no-dev ${PYTHON_EXTRAS:+--extra "$PYTHON_EXTRAS"} -o requirements.txt

# Stage 3: Build the Python packages, compiling those without a wheel for this platform
FROM python:3.15-alpine@sha256:f45f653bdb4fe612ace86462b88f185fbcd54d2a000bff80be87fc09e1605732 AS python-build

RUN apk add --no-cache \
    build-base \
    pkgconfig \
    musl-dev \
    python3-dev \
    libffi-dev \
    openssl-dev \
    gcc

COPY --from=requirements-stage /tmp/backend/requirements.txt /tmp/requirements.txt

# Installed under /install, laid out as /usr/local, so the final stage copies the packages and their scripts
# without the compilers.
RUN pip install --no-cache-dir --prefix=/install --require-hashes -r /tmp/requirements.txt

# Stage 4: Build FastAPI app
FROM python:3.15-alpine@sha256:f45f653bdb4fe612ace86462b88f185fbcd54d2a000bff80be87fc09e1605732

ARG UID=1000
ARG GID=1000
ARG APP_USER=appuser

# TODO: remove this upgrade once a python:3.15-alpine image ships busybox >= 1.38.0-r12 and sqlite-libs >= 3.54.1-r1,
# and pin that image in every stage above instead. The pinned image has older ones, with CVE-2026-124747 and
# CVE-2026-119586, which fail the image scan (.github/workflows/docker-build.yml).
RUN apk upgrade --no-cache

# Install dependencies (privileged — must run before USER). libmagic is what python-magic reads an upload's type with.
RUN apk add --no-cache \
    libmagic \
    curl \
    ca-certificates

# Create configurable non-root user
# Alpine's adduser does not create sparse /var/log/faillog files,
# so --no-log-init (Debian-specific) is not needed here.
RUN addgroup -S -g ${GID} ${APP_USER} \
 && adduser -S -u ${UID} -G ${APP_USER} -h /app -s /sbin/nologin ${APP_USER}

# Pre-create /app and set ownership so the non-root user can write to it
RUN mkdir -p /app && chown -R ${APP_USER}:${APP_USER} /app

# Define environment variables
ENV BEHIND_PROXY=false
# numpy's OpenBLAS reserves about 33 MB for each CPU thread it starts, and the memory limit of an activity parse
# (activity_ingestion/pipeline_service.py) counts it: on a host with many cores nothing would be left for the file.
# The application does no parallel linear algebra.
ENV OPENBLAS_NUM_THREADS=1

# --- Frontend ---
WORKDIR /app/frontend

COPY --from=frontend-build --chown=${UID}:${GID} /tmp/frontend/dist ./dist

# --- Backend ---
WORKDIR /app/backend

COPY --from=python-build /install /usr/local

# Nothing installs packages at runtime, and pip carries vendored libraries of its own.
RUN python -m pip uninstall --yes pip

COPY --chown=${UID}:${GID} backend/app ./

# --- Entrypoint ---
COPY --chown=${UID}:${GID} docker/start.sh /docker-entrypoint.d/start.sh

# Normalize line endings and make the script executable.
# This avoids '/bin/sh\r: no such file or directory' when the file
# is checked out with CRLF on Windows hosts.
RUN sed -i 's/\r$//' /docker-entrypoint.d/start.sh \
 && chmod +x /docker-entrypoint.d/start.sh

# Make port 8080 available to the world outside this container
EXPOSE 8080

# Add a healthcheck on the address start.sh makes uvicorn listen on. A URL needs an IPv6 address in brackets, and a
# connection to a wildcard address (0.0.0.0 or ::) reaches the container itself. The request never goes through a proxy
# set for outbound calls (http_proxy).
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=5 CMD host="${UVICORN_HOST:-localhost}"; case "$host" in *:*) host="[$host]" ;; esac; curl -f --noproxy '*' "http://$host:8080/api/v1/about" || exit 1

# Switch to non-root user - all privileged RUN commands above
USER ${APP_USER}

# Run the FastAPI app
ENTRYPOINT ["/docker-entrypoint.d/start.sh"]