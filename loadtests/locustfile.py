"""Locust load test simulating realistic browsing + JWT-authenticated seat booking."""

from __future__ import annotations

import random
import uuid

from locust import HttpUser, between, task


class TicketBuyer(HttpUser):
    wait_time = between(0.05, 0.25)

    def on_start(self) -> None:
        self.user_id = f"locust_{uuid.uuid4().hex[:8]}"
        self.headers = {"X-Load-Test-Bypass": "true"}
        reg = self.client.post(
            "/api/auth/register",
            json={
                "username": self.user_id,
                "display_name": self.user_id,
                "password": "loadtest_password",
            },
            headers=self.headers,
            name="/api/auth/register",
        )
        if reg.status_code in (200, 201):
            token = reg.json()["access_token"]
            self.headers["Authorization"] = f"Bearer {token}"

    @task(3)
    def browse_seat_map(self) -> None:
        show_id = random.choice([1, 2, 3])
        self.client.get(
            f"/api/shows/{show_id}/seats",
            headers=self.headers,
            name="/api/shows/[id]/seats",
        )

    @task(2)
    def contend_for_hot_seat_and_pay(self) -> None:
        if "Authorization" not in self.headers:
            return
        show_id = 1
        resp = self.client.get(
            f"/api/shows/{show_id}/seats",
            headers=self.headers,
            name="/api/shows/[id]/seats",
        )
        if resp.status_code != 200:
            return
        seats = resp.json().get("seats", [])
        available = [s["id"] for s in seats if s["status"] == "AVAILABLE"]
        if not available:
            return

        target = random.choice(available[:5])
        with self.client.post(
            "/api/bookings/hold",
            json={"show_id": show_id, "seat_ids": [target]},
            headers=self.headers,
            catch_response=True,
            name="/api/bookings/hold",
        ) as hold_res:
            if hold_res.status_code == 201:
                hold_res.success()
                booking_id = hold_res.json()["id"]
                self.client.post(
                    f"/api/bookings/{booking_id}/pay",
                    json={"outcome": "succeed"},
                    headers={**self.headers, "Idempotency-Key": f"locust-{uuid.uuid4().hex}"},
                    name="/api/bookings/[id]/pay",
                )
            elif hold_res.status_code == 409:
                hold_res.success()
            else:
                hold_res.failure(f"Unexpected status {hold_res.status_code}")
