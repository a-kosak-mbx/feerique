FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/reservation
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system reservation \
    && useradd --system --gid reservation reservation \
    && install -d -o reservation -g reservation /data/media
COPY app ./app
USER reservation
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
