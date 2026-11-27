# Bouée — un fil privé par utilisateur avec le S.A.V.
# Image minimale : Python + sqlite3 sont dans la bibliothèque standard,
# aucune dépendance à installer, donc aucune étape de build fragile.
FROM python:3.13-alpine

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
