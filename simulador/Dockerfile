FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY simulador/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY simulador/simulate.py ./simulate.py

CMD ["python", "simulate.py"]
