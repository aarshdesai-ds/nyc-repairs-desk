FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 REPAIRS_DATABASE=/data/repairs.db
WORKDIR /app

# The packages come first, so changing the code doesn't install them again.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Install the app itself in place (-e), so it finds data/ and web/ next to src/.
RUN pip install --no-cache-dir --no-deps -e .

# One worker only: chats, message limits and login attempts are kept in memory.
CMD ["python", "-m", "uvicorn", "repairs_desk.api.app:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
