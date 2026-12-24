FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TWIGGY_DB=/state/genie.sqlite PORT=8878
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /state && chown 10001:10001 /state
COPY server.py store.py commerce.py genie.py ./
COPY data/ data/
COPY web/ web/
USER 10001:10001
EXPOSE 8878
CMD ["sh","-c","exec python -m uvicorn server:app --host 0.0.0.0 --port ${PORT} --workers 1"]
