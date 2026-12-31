FROM python:3-alpine

WORKDIR /app

COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app.py .

# 5079 — только внутри docker-сети. Наружу порт не публикуется в compose.yaml:
# сервис ставит звонки за счёт клиента, и «доступен изнутри сети» вместе с
# проверкой CALL_OUT_SECRET — единственная преграда.
EXPOSE 5079

CMD [ "python", "-u", "./app.py" ]
