# zugpferdchen/web: the zugpferdchen web UI and HTTP API. Build context = repo root
# (see repo_scripts/build-web.sh and .dockerignore).
FROM docker.io/library/python:3.14-slim-trixie AS visualization
ARG VIZ_RELEASE=v2026-12-03
ARG VIZ_FILE=xrechnung-3.0.2-visualization-2026-12-03.zip
ARG VIZ_SHA256=6e35ec10b45a72c36bb4ff120aa0d7722681f8b3b3dfff6069a5014d498d0be1
ADD --checksum=sha256:${VIZ_SHA256} https://github.com/itplr-kosit/xrechnung-visualization/releases/download/${VIZ_RELEASE}/${VIZ_FILE} /tmp/viz.zip
RUN python -m zipfile -e /tmp/viz.zip /viz

FROM docker.io/library/python:3.14-slim-trixie

RUN apt-get update \
 && apt-get install -y --no-install-recommends ghostscript tini \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Dependencies first, pinned by requirements.txt, so this layer survives code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml README_pypi.md LICENSE.md /src/
COPY zugpferdchen /src/zugpferdchen
# --no-deps + pip check: a dependency missing from requirements.txt fails the build.
RUN pip install --no-cache-dir --no-deps /src \
 && pip check \
 && rm -rf /src \
 && mkdir /data && chown 1000:1000 /data
COPY --from=visualization /viz/xsl visualization

# Changes with every build, so it comes after the cached layers.
ARG BUILDTIME=unknown
LABEL org.opencontainers.image.title="zugpferdchen/web" \
      org.opencontainers.image.source="https://github.com/vroomfondel/zugpferdchen" \
      org.opencontainers.image.created="${BUILDTIME}"

ENV DATA_DIR=/data PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BUILDTIME=${BUILDTIME}
USER 1000:1000
EXPOSE 8080
# tini as PID 1 reaps orphans of ghostscript and forwards signals
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "zugpferdchen.asgi:app", "--host", "0.0.0.0", "--port", "8080"]
