FROM python:3-alpine

EXPOSE 5078

WORKDIR /app

COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

COPY models/ models/
COPY app.py .

CMD [ "python", "-u", "./app.py"]