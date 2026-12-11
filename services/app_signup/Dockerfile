FROM python:3-alpine

EXPOSE 8890

WORKDIR /app

COPY app.py .
COPY templates/ templates/
COPY requirements.txt .

RUN python -m pip install --user --no-cache-dir -r requirements.txt

CMD ["python", "-u", "./app.py"]
