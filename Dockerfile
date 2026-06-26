# ──────────────────────────────────────────────
# QueueStorm Investigator – Dockerfile
# Multi-stage build for a lean production image
# ──────────────────────────────────────────────

# ── Stage 1: Build & install dependencies ──
FROM python:3.12-slim AS builder

WORKDIR /build

# Install dependencies into a virtual-env so we can copy it cleanly
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Stage 2: Production image ──
FROM python:3.12-slim AS production

LABEL maintainer="QueueStorm Team"
LABEL description="QueueStorm Investigator Service for SupportOps Ticket Analysis"

# Copy the pre-built virtual-env from the builder stage
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Create a non-root user for security
RUN groupadd --gid 1000 appuser && \
    useradd --uid 1000 --gid appuser --create-home appuser

WORKDIR /home/appuser/service

# Copy application source code
COPY app/ ./app/
COPY static/ ./static/
COPY tests/ ./tests/

# Change ownership
RUN chown -R appuser:appuser /home/appuser/service

# Switch to non-root user
USER appuser

# Default port – overridable via $PORT env variable
ENV PORT=8000
EXPOSE ${PORT}

# Health check – ping /health every 30s
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:${PORT}/health')" || exit 1

# Start uvicorn
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
