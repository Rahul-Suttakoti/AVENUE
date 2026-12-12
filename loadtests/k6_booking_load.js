import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  scenarios: {
    flash_sale_contention: {
      executor: "ramping-vus",
      startVUs: 10,
      stages: [
        { duration: "10s", target: 50 },
        { duration: "20s", target: 100 },
        { duration: "10s", target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<250"],
  },
};

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";

export default function () {
  const userId = `k6-user-${__VU}-${__ITER}`;
  const headers = {
    "Content-Type": "application/json",
    "X-Load-Test-Bypass": "true",
    "X-User-Id": userId,
  };

  const mapRes = http.get(`${BASE_URL}/api/shows/1/seats`, { headers });
  check(mapRes, { "seat map 200": (r) => r.status === 200 });

  if (mapRes.status === 200) {
    const body = mapRes.json();
    const available = (body.seats || []).filter((s) => s.status === "AVAILABLE");
    if (available.length > 0) {
      const target = available[Math.floor(Math.random() * Math.min(available.length, 6))];
      const holdRes = http.post(
        `${BASE_URL}/api/bookings/hold`,
        JSON.stringify({ show_id: 1, seat_ids: [target.id], user_id: userId }),
        { headers }
      );
      check(holdRes, {
        "hold 201 or 409": (r) => r.status === 201 || r.status === 409,
      });
    }
  }
  sleep(0.05);
}
