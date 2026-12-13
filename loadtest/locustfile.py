from __future__ import annotations

from locust import HttpUser, between, task


class BrowseUser(HttpUser):
    """Phase 0 smoke user: hammers the health endpoint.

    Later phases add BookingRaceUser / SpikeUser scenarios that exercise the
    real hold + checkout contention against the live stack.
    """

    wait_time = between(0.5, 1.5)

    @task
    def health(self) -> None:
        self.client.get("/health", name="/health")
