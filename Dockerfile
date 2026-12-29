FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
USER root
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

EXPOSE 8080/tcp
CMD ["python", "-m", "app.main", "--data-dir", "/data"]
