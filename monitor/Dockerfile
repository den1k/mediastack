FROM python:3.12-alpine
WORKDIR /app
COPY monitor.py bot.py media.py api.py ./
# monitor.py: download notifications; bot.py: Telegram; api.py: HTTP/MCP bot API
CMD ["sh", "-c", "python3 -u monitor.py & python3 -u api.py & python3 -u bot.py"]
