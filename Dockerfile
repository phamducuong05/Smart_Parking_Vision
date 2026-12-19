FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install lightweight DB & migration dependencies for Docker Compose `migrate` service
RUN pip install --no-cache-dir \
    "sqlalchemy>=2.0.0" \
    "alembic>=1.14.0" \
    "psycopg[binary]>=3.2.0" \
    "pydantic-settings>=2.6.0" \
    "tzdata>=2024.1"

COPY alembic.ini ./
COPY alembic ./alembic
COPY src/core ./src/core
COPY src/models ./src/models
COPY src/__init__.py ./src/__init__.py

CMD ["alembic", "upgrade", "head"]
