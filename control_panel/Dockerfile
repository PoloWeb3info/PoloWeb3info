FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONTROL_PANEL_HOST=0.0.0.0 \
    CONTROL_PANEL_PORT=8080 \
    BOT_DIR=/opt/binance-spot-grid \
    STATUS_PATH=/opt/binance-spot-grid/data/status.json \
    BOT_ENV_PATH=/opt/binance-spot-grid/.env

# Docker CLI + Compose plugin so we can run `docker compose` against the host socket.
# RISK: docker.sock mount grants root-equivalent control of the host Docker daemon.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSL https://download.docker.com/linux/static/stable/x86_64/docker-27.5.1.tgz \
      | tar -xz --strip-components=1 -C /usr/local/bin docker/docker \
    && mkdir -p /usr/local/lib/docker/cli-plugins \
    && curl -fsSL https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64 \
      -o /usr/local/lib/docker/cli-plugins/docker-compose \
    && chmod +x /usr/local/bin/docker /usr/local/lib/docker/cli-plugins/docker-compose \
    && apt-get purge -y curl \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-panel.txt .
RUN pip install --no-cache-dir -r requirements-panel.txt

COPY control_panel ./control_panel

EXPOSE 8080

CMD ["python", "-m", "control_panel"]
