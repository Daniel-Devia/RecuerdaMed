FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# data/ guarda la base de datos y las claves de notificación: móntalo como volumen persistente.
VOLUME ["/app/data"]
EXPOSE 8000
# Un solo proceso: el planificador de recordatorios vive dentro de la app.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
