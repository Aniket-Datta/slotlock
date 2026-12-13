# SlotLock — Backend

FastAPI + async SQLAlchemy 2.0 + PostgreSQL + Redis backend for the SlotLock
concurrency-safe booking platform.

## Run locally (without Docker)

```bash
cd backend
python -m venv .venv
. .venv/Scripts/activate      # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

Requires a PostgreSQL database and Redis reachable via `DATABASE_URL` / `REDIS_URL`.

## Run via Docker (from repo root)

```bash
docker compose up --build backend
```

## Health

`GET /health` → `{"status": "ok", "db": <bool>, "redis": <bool>}` (always HTTP 200).

## Layout

```
app/
  api/        # routers (health today; auth/events/holds/checkout later)
  core/       # config + async db session
  models/     # SQLAlchemy Base + models (populated in Phase 1)
  schemas/    # Pydantic schemas
  services/   # business logic (booking core lives here, Phase 4)
  worker/     # background worker (Phase 7)
tests/        # pytest
alembic/      # migrations
```

## Tests / lint

```bash
ruff check .
pytest
```
