# One container for the hosted demo. For the full setup, use docker-compose.yml.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends postgresql redis-server \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY baseline ./baseline
COPY db ./db
COPY demo ./demo
RUN useradd --create-home appuser
USER appuser
EXPOSE 8000
CMD ["sh", "demo/start.sh"]
