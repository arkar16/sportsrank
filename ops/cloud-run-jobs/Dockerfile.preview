FROM node:22-bookworm-slim AS node
FROM python:3.12-slim-bookworm

ENV UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/worker-venv \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    PYTHONPATH=. TMPDIR=/work/tmp
RUN apt-get update && apt-get install -y --no-install-recommends git python3-yaml chromium fonts-liberation \
    && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir uv==0.13.6
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

WORKDIR /opt/source
ADD sportsrank.tar.gz ./
COPY revision /opt/worker-revision
RUN uv sync --locked --no-dev && uv cache clean && ln -s /opt/worker-venv .venv \
    && useradd --create-home --uid 10001 sportsrank
USER sportsrank
ENTRYPOINT ["bash", "/opt/source/ops/cloud-run-jobs/entrypoint.sh"]
CMD ["verify-release"]
