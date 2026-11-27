# Bouée — one private thread per user with the support team.
#
# Minimal image: Python and sqlite3 are in the standard library, so there is
# nothing to install and no fragile build step.
FROM python:3.13-alpine

# The base image's packages do not move while its digest stays the same:
# measured on 2026-11-27, `docker compose build --pull` left OpenSSL at 3.5.9-r0
# although the 3.5.9-r1 fix was already published. Packages are therefore
# upgraded explicitly. Accepted trade-off: two builds of the same commit may
# differ, since they take whatever packages are current.
RUN apk upgrade --no-cache

RUN adduser -D -u 10001 bouee

WORKDIR /app
COPY app.py /app/app.py
COPY static/ /app/static/

RUN mkdir -p /data && chown bouee:bouee /data
USER bouee

ENV PORT=8000 \
    BOUEE_DB=/data/bouee.db \
    BOUEE_INDEX=/app/static/index.html

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=2).status==200 else 1)"

CMD ["python", "/app/app.py"]
