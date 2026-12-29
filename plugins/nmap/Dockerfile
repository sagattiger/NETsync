# Build context: the plugins/ folder (docker build -f nmap/Dockerfile plugins)
FROM python:3.12-alpine
RUN apk add --no-cache nmap nmap-scripts && \
    pip install --no-cache-dir "fastapi>=0.115" "uvicorn>=0.30" "httpx>=0.27" && \
    adduser -S -D -H -u 10001 plugin
WORKDIR /app
COPY sdk/netsync_plugin.py nmap/app.py nmap/scanner.py ./
USER plugin
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
