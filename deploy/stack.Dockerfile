FROM python:3.12-slim AS agent
RUN apt-get update && apt-get install -y --no-install-recommends git lsof bubblewrap && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/atandra
COPY pyproject.toml README.md requirements.txt ./
COPY app ./app
COPY atandra ./atandra
COPY examples/shipyard.log ./examples/shipyard.log
RUN pip install --no-cache-dir '.[agent]' -r requirements.txt && useradd --uid 1000 --create-home atandra \
    && mkdir -p /var/lib/atandra && chown atandra:atandra /var/lib/atandra \
    && ln -s /opt/atandra /opt/aegis && ln -s /var/lib/atandra /var/lib/aegis
# The two links keep paths saved before the rename (/opt/aegis, /var/lib/aegis) working.
ENV HOME=/var/lib/atandra
USER atandra
CMD ["python", "-m", "uvicorn", "atandra.agui:create_app", "--factory", "--host", "0.0.0.0", "--port", "8601", "--workers", "1"]

FROM node:24-bookworm-slim AS gateway
WORKDIR /opt/gateway
COPY gateway/package*.json ./
RUN npm ci --omit=dev
COPY gateway/server.ts ./
USER node
CMD ["node", "server.ts"]

FROM node:24-bookworm-slim AS frontend-build
WORKDIR /opt/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src ./src
COPY frontend/public ./public
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
RUN npm run build

FROM nginx:stable-alpine AS web
COPY --from=frontend-build /opt/frontend/dist /usr/share/nginx/html
COPY deploy/stack.nginx.conf /etc/nginx/conf.d/default.conf
