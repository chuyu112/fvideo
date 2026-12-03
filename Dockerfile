FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY kernel ./kernel
COPY transports ./transports
COPY server ./server
COPY plugins ./plugins

RUN pip install --no-cache-dir ".[mcp,postgres]"

EXPOSE 8080
CMD ["uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8080"]
