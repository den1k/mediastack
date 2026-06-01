FROM python:3.12-alpine
WORKDIR /app
COPY monitor.py bot.py ./
CMD ["sh", "-c", "python3 -u monitor.py & python3 -u bot.py"]
