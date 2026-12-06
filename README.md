# SlotLock: Concurrency-Safe Booking Platform

[![CI](https://github.com/Aniket-Datta/slotlock/actions/workflows/ci.yml/badge.svg)](https://github.com/Aniket-Datta/slotlock/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![Python](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg)](https://www.postgresql.org/)
[![Redis](https://img.shields.io/badge/Redis-7-DC382D.svg)](https://redis.io/)

A full-stack ticket and slot booking platform built so that **two people can never book the same seat**, even under heavy load. Users browse events, pick seats on a live seat map, hold them for 10 minutes, pay, and get a confirmation.

**Live demo:** https://YOUR-APP-URL  _(replace after deploying)_
**API docs (Swagger):** https://YOUR-API-URL/docs  _(replace after deploying)_
**Demo login:** `demo@slotlock.dev` / `demo1234`

> 📌 Build plan: see [`PLAN.md`](./PLAN.md) for the full phase-by-phase development roadmap.
> Screenshot or GIF of the seat map goes here.

---

## Why this project

Booking systems fail in one classic way: two requests read the same seat as "available" at the same moment and both succeed. This project treats that as the core problem and solves it with database-level guarantees, then proves it with a load test.

## Features

- Event and slot listings with a real-time seat map (WebSocket updates)
- Seat holds that expire automatically after 10 minutes
- Checkout with Stripe test mode and idempotent payment webhooks
- JWT auth, role-based access (user / organizer / admin)
- Organizer dashboard: create events, set seat layouts, view sales
- Rate limiting on hold and booking endpoints
- Load test suite with a published result (see below)

## Architecture

```mermaid
flowchart LR
    U[Browser<br/>React + TypeScript] -->|REST| API[FastAPI API]
    U <-->|WebSocket<br/>seat updates| API
    API -->|SQL, row locks| PG[(PostgreSQL<br/>source of truth)]
    API -->|cache, rate limit,<br/>pub/sub| R[(Redis)]
    API -->|create checkout| S[Stripe Test Mode]
    S -->|webhook| API
    W[Worker<br/>expiry sweeper] -->|release expired holds| PG
    W -->|publish seat events| R
    R -->|pub/sub| API
```

| Component | Responsibility |
|---|---|
| React frontend | Seat map, checkout flow, organizer dashboard |
| FastAPI | REST API, auth, WebSocket gateway |
| PostgreSQL | Authoritative seat state, bookings, payments |
| Redis | Seat-map cache, rate limiting, pub/sub fan-out across API instances |
| Worker | Releases expired holds, reconciles stuck payments |
| Stripe (test mode) | Payments and webhooks |

## How double-booking is prevented

Postgres is the single source of truth. Redis is never trusted for correctness.

1. **Hold a seat** is one atomic statement, so there is no read-then-write gap:

   ```sql
   UPDATE seats
   SET status = 'held', held_by = :user_id, held_until = now() + interval '10 minutes'
   WHERE id = ANY(:seat_ids)
     AND event_id = :event_id
     AND (status = 'available' OR (status = 'held' AND held_until < now()))
   RETURNING id;
   ```

   If fewer rows come back than requested, the hold fails and nothing is held (all-or-nothing inside one transaction).

2. **Confirm a booking** locks the held rows with `SELECT ... FOR UPDATE`, checks the hold still belongs to the user and has not expired, then marks them `booked`.
3. **Safety net:** a unique constraint on `bookings(event_id, seat_id)` means that even if application logic has a bug, the database rejects a second booking.
4. **Deadlock avoidance:** seat IDs are always locked in sorted order.

### Idempotent payments

Stripe may deliver the same webhook more than once, and clients may retry checkout.

- Every checkout request carries an `Idempotency-Key`, stored in a `payments` table with a unique constraint.
- Webhook handler records `stripe_event_id` (unique) first; a duplicate insert means "already processed" and returns 200 without side effects.
- Booking confirmation and payment status update happen in a single transaction.

### Booking flow

```mermaid
sequenceDiagram
    participant U as User
    participant A as API
    participant D as PostgreSQL
    participant S as Stripe
    U->>A: POST /holds (seat ids)
    A->>D: atomic UPDATE (available -> held)
    D-->>A: held seats
    A-->>U: 201 + expires_at
    U->>A: POST /checkout (Idempotency-Key)
    A->>S: create payment intent
    S-->>U: payment confirmed
    S->>A: webhook payment_succeeded
    A->>D: record event id (unique), lock seats, mark booked
    A-->>U: WebSocket: booking confirmed
```

## Data model

```mermaid
erDiagram
    USERS ||--o{ BOOKINGS : makes
    EVENTS ||--o{ SEATS : has
    SEATS ||--o| BOOKINGS : "booked as"
    BOOKINGS ||--|| PAYMENTS : "paid by"
    USERS {
        uuid id PK
        text email
        text role
    }
    EVENTS {
        uuid id PK
        text title
        timestamptz starts_at
    }
    SEATS {
        uuid id PK
        uuid event_id FK
        text label
        text status
        uuid held_by
        timestamptz held_until
    }
    BOOKINGS {
        uuid id PK
        uuid seat_id FK "unique with event_id"
        uuid user_id FK
    }
    PAYMENTS {
        uuid id PK
        text idempotency_key "unique"
        text stripe_event_id "unique"
        text status
    }
```

## Load test results

Tool: Locust. Scenario: N users simultaneously try to hold the same small pool of seats, then complete payment.

| Metric | Result |
|---|---|
| Concurrent users | _fill in_ |
| Seats contested | _fill in_ |
| Successful bookings | _fill in_ |
| Double bookings | _fill in (target: 0)_ |
| p95 latency (hold endpoint) | _fill in_ |

Run it yourself: `docker compose run loadtest`. Only publish numbers you actually measured.

## Tech stack

- **Backend:** Python, FastAPI, SQLAlchemy, Alembic, PostgreSQL, Redis
- **Frontend:** React, TypeScript, TanStack Query, Tailwind
- **Infra:** Docker, Docker Compose, GitHub Actions (lint, tests), deployed on Render / Railway
- **Testing:** pytest, Locust

## Run locally

```bash
git clone https://github.com/Aniket-Datta/slotlock.git
cd slotlock
cp .env.example .env        # add your Stripe test keys
docker compose up --build
```

- Frontend: http://localhost:3000
- API docs: http://localhost:8000/docs

## Project structure

```
slotlock/
  backend/
    app/
      api/          # routes: auth, events, holds, checkout, webhooks
      core/         # config, security, rate limiting
      models/       # SQLAlchemy models
      services/     # booking logic (locking lives here)
      worker/       # expiry sweeper
    tests/
    alembic/
  frontend/
    src/
  loadtest/         # locustfile.py
  docker-compose.yml
  README.md
```

## Design decisions and trade-offs

- **Postgres over Redis for correctness.** Redis locks can be lost on failover; a database constraint cannot.
- **Optimistic hold, not a global lock.** The conditional `UPDATE` scales better than serializing all bookings per event.
- **Holds expire lazily and actively.** The query treats expired holds as available immediately; the worker cleans up and notifies clients.

## Roadmap

- Waiting room for very high-demand events
- Refunds and cancellation flow
- Email confirmations via a queue

See [`PLAN.md`](./PLAN.md) for the phased delivery plan behind this roadmap.

## License

Released under the [MIT License](./LICENSE).
