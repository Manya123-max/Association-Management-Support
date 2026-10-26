# Backend Dockerfile for Customer Management Support
FROM python:3.11-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BACKEND_HOST=0.0.0.0 \
    BACKEND_PORT=8000

# Set working directory
WORKDIR /app

# Install system dependencies if needed (e.g. gcc, curl, tesseract-ocr)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Copy dependencies list
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend application code
COPY . .

# Ensure data directory exists
RUN mkdir -p /app/data

# Expose port
EXPOSE 8000

# Start Uvicorn application server (migrations run via dedicated one-shot runner)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
