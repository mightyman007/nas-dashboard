FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NAS_DASHBOARD_CONFIG=/config/config.toml

WORKDIR /app

COPY server/requirements.txt /app/server/requirements.txt
RUN pip install --no-cache-dir -r /app/server/requirements.txt

COPY server/__init__.py /app/server/__init__.py
COPY server/app /app/server/app
COPY frontend/dist /app/frontend/dist

EXPOSE 8788

CMD ["uvicorn", "server.app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8788"]
