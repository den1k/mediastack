FROM python:3.12-alpine
WORKDIR /app
COPY start.py monitor.py bot.py media.py api.py ./
# monitor.py: download notifications; bot.py: Telegram; api.py: HTTP/MCP bot API.
# start.py exits if any of them dies so restart: unless-stopped revives all three.
CMD ["python3", "-u", "start.py"]
