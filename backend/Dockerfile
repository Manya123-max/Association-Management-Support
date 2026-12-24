# Backend Dockerfile for Customer Management Support
FROM python:3.11-slim

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BACKEND_HOST=0.0.0.0 \
    BACKEND_PORT=8000

# Set working directory
WORKDIR /app

# Install system dependencies if needed (e.g. gcc, curl, git)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Create unprivileged runtime user and group
RUN addgroup --system appuser && adduser --system --ingroup appuser appuser

# Copy dependencies list
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Copy backend application code
COPY . .

# Ensure writable non-root data directory exists
RUN mkdir -p /app/data && chown -R appuser:appuser /app

USER appuser

# Expose port
EXPOSE 8000

# Run database migrations as a deploy step, then start Uvicorn server
CMD ["sh", "-c", "python -m app.db.migrate && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
