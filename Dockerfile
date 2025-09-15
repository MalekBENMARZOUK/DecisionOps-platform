FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

RUN apt-get update \
    && apt-get install --no-install-recommends -y build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir --prefix=/install .


FROM python:3.11-slim AS base

LABEL maintainer="Malek Ben Marzouk"
LABEL description="DecisionOps Platform - optimization-as-a-service"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install --no-install-recommends -y curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system appgroup \
    && useradd --system --gid appgroup --no-create-home appuser

COPY --from=builder /install /usr/local
COPY src ./src
COPY dashboard ./dashboard
COPY alembic.ini ./
COPY alembic ./alembic

RUN chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000 8501

CMD ["uvicorn", "decisionops.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
