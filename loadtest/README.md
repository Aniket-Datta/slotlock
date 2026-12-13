# SlotLock — Load Testing

Locust-based load tests. Phase 0 ships a smoke user hitting `/health`; later
phases add the booking-race and burst-spike scenarios that prove zero
double-bookings under contention.

## Run the smoke test (headless, via Docker Compose `load` profile)

```bash
docker compose run --rm loadtest
```

## Interactive web UI

```bash
docker compose run --rm --service-ports -p 8089:8089 loadtest \
  -f /mnt/locust/locustfile.py --host http://backend:8000
```

Then open http://localhost:8089.
