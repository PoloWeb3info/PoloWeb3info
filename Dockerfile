FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PAPER=true

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY binance_spot_grid ./binance_spot_grid
COPY config.yaml .
COPY .env.example .

RUN mkdir -p /app/data

VOLUME ["/app/data"]

CMD ["python", "-m", "binance_spot_grid"]
