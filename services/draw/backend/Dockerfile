# ExcaliDash's server, unchanged, which has the drawings. It runs as uid 1000 here, like AI Studio's other services, because that is whose
# folders it writes to. https://github.com/ZimengXiong/ExcaliDash (LGPL-3.0). Take the same version as in ../web/Dockerfile.
FROM zimengxiong/excalidash-backend:0.8.0@sha256:ce802547c47a65dbd6184513cb0d04f7e9216cb17120f68e350cf6cb6f412fbf

USER root
RUN deluser node \
    && adduser --disabled-password --uid 1000 app \
    && chown -R app:app /app/dist /app/uploads /app/prisma

# Nobody signs in: it is only reached through AI Studio's gateway, which asks for the password. For the same reason, everyone has the same
# address, so its limits for each address have to be high. It asks nothing of the internet.
ENV NODE_ENV=production \
    PORT=8000 \
    DATABASE_PROVIDER=sqlite \
    DATABASE_URL=file:/app/prisma/dev.db \
    AUTH_MODE=disabled \
    TRUST_PROXY=false \
    ENFORCE_HTTPS_REDIRECT=false \
    UPDATE_CHECK_OUTBOUND=false \
    RATE_LIMIT_MAX_REQUESTS=1000000 \
    CSRF_MAX_REQUESTS=100000 \
    SNAPSHOT_RETENTION_DAYS=30 \
    SNAPSHOT_MIN_INTERVAL_SECONDS=60

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:8000/health').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"

# A lock that is left from a power cut would keep it from starting ever again. Nobody else uses this folder.
ENTRYPOINT ["/sbin/tini", "-s", "--", "sh", "-c", "rmdir /app/prisma/.migration-lock 2>/dev/null; exec ./docker-entrypoint.sh"]
