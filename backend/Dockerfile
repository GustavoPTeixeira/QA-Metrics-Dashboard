FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml .
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .

RUN pip install --no-cache-dir -e .

EXPOSE 8000

# Migrations sempre; dados de demonstração só num banco vazio e se SEED_DEMO_DATA=1
CMD ["sh", "-c", "python -m app.db.migrate && if [ \"$SEED_DEMO_DATA\" = \"1\" ]; then python -m app.seeds.cli --if-empty; fi && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]