FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REPAIRS_DATABASE=/data/repairs.db
WORKDIR /app

# The packages come first, so changing the code doesn't install them again.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# One worker only: chats, message limits and login attempts are kept in memory.
CMD ["python", "-m", "uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
