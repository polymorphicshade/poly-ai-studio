# ExcaliDash's pages, unchanged except for one more script, on a web server that lets AI Studio show them in its own page.
# https://github.com/ZimengXiong/ExcaliDash (LGPL-3.0). Take the same version as in ../backend/Dockerfile.
FROM zimengxiong/excalidash-frontend:0.8.0@sha256:73309deaf8006bca9c0e6e8783233b6c19a64dbc5d5fe74b9867f9eca0ad049a

USER root
RUN adduser --disabled-password --uid 1000 app
COPY nginx.conf /etc/nginx/nginx.conf
COPY studio.js /usr/share/nginx/html/studio.js
# Before the scripts of the page itself
RUN sed -i 's|<head>|<head><script src="/studio.js"></script>|' /usr/share/nginx/html/index.html \
    && grep -q '<script src="/studio.js">' /usr/share/nginx/html/index.html \
    && chmod 644 /etc/nginx/nginx.conf /usr/share/nginx/html/studio.js

USER app
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz

ENTRYPOINT []
CMD ["nginx", "-c", "/etc/nginx/nginx.conf", "-g", "daemon off;"]
