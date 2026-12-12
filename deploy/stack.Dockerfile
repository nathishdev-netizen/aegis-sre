FROM python:3.12-slim AS agent
RUN apt-get update && apt-get install -y --no-install-recommends git lsof && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/aegis
COPY pyproject.toml README.md requirements.txt ./
COPY app ./app
COPY aegis ./aegis
COPY examples/shipyard.log ./examples/shipyard.log
RUN pip install --no-cache-dir '.[agent]' -r requirements.txt && useradd --uid 1000 --create-home aegis \
    && mkdir -p /var/lib/aegis && chown aegis:aegis /var/lib/aegis
ENV HOME=/var/lib/aegis
USER aegis
CMD ["python", "-m", "uvicorn", "aegis.agui:create_app", "--factory", "--host", "0.0.0.0", "--port", "8601", "--workers", "1"]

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
RUN apk add --no-cache apache2-utils
COPY --from=frontend-build /opt/frontend/dist /usr/share/nginx/html
COPY deploy/stack.nginx.conf /etc/nginx/templates/default.conf.template
COPY deploy/stack-web-entrypoint.sh /docker-entrypoint.d/15-aegis-auth.sh
RUN chmod +x /docker-entrypoint.d/15-aegis-auth.sh
ENV NGINX_ENVSUBST_FILTER=AEGIS_OPERATOR_TOKEN
