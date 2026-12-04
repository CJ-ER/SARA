# SARA en un contenedor (sin dependencias: solo Python).
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    SARA_HOST=0.0.0.0 \
    SARA_PUERTO=8765

COPY sara ./sara
COPY config ./config
COPY tests ./tests
COPY .env.example ./

RUN useradd --create-home --uid 1000 sara && mkdir -p /app/data && chown -R sara /app/data
USER sara

EXPOSE 8765
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8765')+'/api/salud', timeout=3)" || exit 1

CMD ["python", "-m", "sara", "servidor", "--no-abrir"]
