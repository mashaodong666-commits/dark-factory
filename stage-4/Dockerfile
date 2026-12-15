FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    DATA_DIR=/app/data

WORKDIR /app
COPY app.py service.py versions.py dashboard.html /app/
RUN mkdir -p /app/data

EXPOSE 8080
CMD ["python", "app.py"]