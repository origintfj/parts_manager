FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data PORT=8080
WORKDIR /app
# Starlark interpreter for CEM export scripts (see docs/exports.md).
RUN pip install --no-cache-dir starlark-pyo3==2026.1.3
# Application modules only; tests are excluded by .dockerignore.
COPY *.py ./
COPY static ./static
# /data is a NAS bind mount, created by the owner before deployment.
# Compose selects that owner's UID:GID; image ownership would be hidden.
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import socket; s=socket.create_connection(('127.0.0.1',8080),3); s.close()"
CMD ["python", "app.py"]
