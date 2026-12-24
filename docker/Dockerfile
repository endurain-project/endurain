# Stage 0: Pin uv version
FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv-dist

# Stage 1: Build Vue.js app
FROM node:26-slim@sha256:d1bc497dd8ceb2b022365a924f667bca16d1cfe64079911ede70f426a8346818 AS frontend-build

# Set the working directory to /tmp/frontend
WORKDIR /tmp/frontend

# Copy and install dependencies
COPY frontend/package*.json ./
RUN npm ci --prefer-offline --ignore-scripts

# Copy the frontend directory
COPY frontend ./

# Build the app; type-checking runs in CI (`npm run check`), not in the image build
RUN npm run build-only

# Stage 2: Install requirements
FROM python:3.15-alpine@sha256:93eab76ffab2e66f6de1d23462282416ab6f0d99938f18d5f2d2ba4fc3845b23 AS requirements-stage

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
FROM python:3.15-alpine@sha256:93eab76ffab2e66f6de1d23462282416ab6f0d99938f18d5f2d2ba4fc3845b23 AS python-build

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
FROM python:3.15-alpine@sha256:93eab76ffab2e66f6de1d23462282416ab6f0d99938f18d5f2d2ba4fc3845b23

ARG UID=1000
ARG GID=1000
ARG APP_USER=appuser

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

# Add a healthcheck: the liveness probe of the role the container runs. The migration step listens on nothing.
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=5 CMD \
    case "${APP_ROLE:-api}" in \
        migrate) exit 0 ;; \
        worker|scheduler) port="${HEALTH_PORT:-8081}" ;; \
        *) port=8080 ;; \
    esac; \
    curl -fsS "http://localhost:$port/api/v1/health/live" || exit 1

# Switch to non-root user - all privileged RUN commands above
USER ${APP_USER}

# Run the FastAPI app
ENTRYPOINT ["/docker-entrypoint.d/start.sh"]