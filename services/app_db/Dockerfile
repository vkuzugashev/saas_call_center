FROM python:3-alpine

COPY requirements.txt .

RUN python -m pip install --user --no-cache-dir -r requirements.txt

COPY app.py .
COPY models/ models/

CMD [ "python", "-u", "./app.py"]