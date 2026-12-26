FROM node:24-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci --ignore-scripts
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TWIGGY_DB=/state/genie.sqlite PORT=8878
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 ca-certificates && apt-get clean
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /state && chown 10001:10001 /state
COPY embeddings.py retrieval.py ./
COPY data/ data/
ARG WITH_EMBEDDINGS=1
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
RUN if [ "$WITH_EMBEDDINGS" = "1" ]; then python embeddings.py; fi
COPY server.py store.py commerce.py genie.py ./
COPY --from=ui /ui/dist/ frontend/dist/
USER 10001:10001
EXPOSE 8878
CMD ["sh","-c","exec python -m uvicorn server:app --host 0.0.0.0 --port ${PORT} --workers 1"]
