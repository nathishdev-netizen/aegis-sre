#!/bin/sh
set -eu
case "${AEGIS_OPERATOR_TOKEN:-}" in
  ''|*[!a-zA-Z0-9_-]*) echo 'Use a URL-safe AEGIS_OPERATOR_TOKEN for the web proxy.' >&2; exit 1 ;;
esac
case "${AEGIS_WEB_USER:-}" in
  ''|*[!a-zA-Z0-9_-]*) echo 'AEGIS_WEB_USER must contain only letters, digits, underscores or hyphens.' >&2; exit 1 ;;
esac
: "${AEGIS_WEB_PASSWORD:?Set a web password}"
umask 077
printf '%s\n' "$AEGIS_WEB_PASSWORD" | htpasswd -i -B -c /etc/nginx/aegis.htpasswd "$AEGIS_WEB_USER" >/dev/null 2>&1
chown nginx:nginx /etc/nginx/aegis.htpasswd
