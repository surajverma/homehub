# The CSS, fonts and icons are the same on every processor, so they are built once on the build machine's own
FROM --platform=$BUILDPLATFORM node:26-alpine AS assets

WORKDIR /app
COPY package.json ./
RUN npm install --no-audit --no-fund
COPY scripts ./scripts
COPY static/input.css ./static/
COPY templates ./templates
# Page scripts use Tailwind classes too, so Tailwind must see them when it builds the CSS
COPY static/js ./static/js
RUN npm run build:css

FROM python:3.15-alpine AS builder

WORKDIR /app

# Build dependencies
RUN apk add --no-cache \
    build-base \
    zlib-dev \
    jpeg-dev

COPY requirements.txt .
# Installed under /install so the runtime stage can copy just the packages and their scripts
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.15-alpine

WORKDIR /app

# Build argument for app version (injected by CI) and environment variable for runtime
ARG APP_VERSION=dev
ENV SW_CACHE_VERSION=$APP_VERSION
# Log lines reach `docker logs` as they are written
ENV PYTHONUNBUFFERED=1

# Runtime-only packages
RUN apk add --no-cache \
    ffmpeg \
    ghostscript \
    libjpeg-turbo \
    zlib \
    libstdc++

# Copy installed packages and their scripts (gunicorn, pybabel) from builder
COPY --from=builder /install /usr/local

# Copy application code
COPY . /app

# Compile the translation catalogs (.po) into the .mo files the app reads
RUN pybabel compile -d translations

# Copy the built CSS, fonts, icons and htmx
COPY --from=assets /app/static/output.css /app/static/output.css
COPY --from=assets /app/static/vendor /app/static/vendor

EXPOSE 5000

# /healthz answers without a login and checks the database
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:5000/healthz || exit 1

# One process (SQLite, in-process download threads) with threads so a slow upload or PDF job does not block everyone.
# Keep -w 1: the lock that stops two requests generating the same recurring item (app/recurrence.py) only works
# inside one process.
# Errors and HomeHub's own messages go to the log; one line per request is off (every page loads many files).
# To see requests too, set GUNICORN_CMD_ARGS=--access-logfile - in compose.yml (gunicorn reads it at start).
CMD ["gunicorn", "wsgi:app", "-w", "1", "-k", "gthread", "--threads", "4", "-b", "0.0.0.0:5000", "--error-logfile", "-"]