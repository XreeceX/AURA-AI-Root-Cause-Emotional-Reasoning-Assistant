FROM python:3.12-slim

WORKDIR /aura
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend backend
COPY frontend frontend
COPY profile.example.yaml .

ENV AURA_DATA_DIR=/data
VOLUME /data
WORKDIR /aura/backend
EXPOSE 8000

# 0.0.0.0 inside the container only. Publish to localhost: docker run -p 127.0.0.1:8000:8000 -v X:\AURA-data:/data aura
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
