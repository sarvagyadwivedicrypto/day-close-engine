FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY dayclose ./dayclose
RUN pip install --no-cache-dir . && useradd --create-home app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"]
CMD ["sh", "-c", "python -m dayclose migrate && exec python -m dayclose serve --host 0.0.0.0"]
