# AVENUE

**DISCOVER MORE. EXPERIENCE MORE.**

Your city. Your experiences.
Movies · Events · Experiences

---

AVENUE is a seat booking platform that never double-books.

It is a high-concurrency seat reservation system engineered to prevent double-booking race conditions under heavy concurrent load using **defense in depth**: atomic conditional SQL updates, deterministic sorted row locking, database partial unique constraints, hold-expiry sweeping, idempotent payments, and Redis read caching.

---

## End-to-End Architecture

```mermaid
flowchart LR
    UI["AVENUE React UI"] -->|Browse / Hold / Pay| API["FastAPI (Async Python)"]
    API -->|SSE Live Updates /api/stream| UI
    API -->|1. Read Cache / Rate Limit / Queue| Redis["Redis (Support Only)"]
    Redis -.->|Cache Miss / Invalidate| API
    API -->|2. Atomic Claim / FOR UPDATE / Unique Index| PG["PostgreSQL (Source of Truth)"]
    Sweeper["Hold-Expiry Sweeper Worker"] -->|Release Expired Holds| PG
    Sweeper -->|Invalidate Stale Map| Redis
    Sync["District Catalog, Cinema & Poster Sync"] -->|Upsert Shows, Cinemas & Posters| PG
    Gateway["Mock Payment Gateway"] -->|Duplicate / Out-of-Order Webhooks| API
```

### Live Experience & Discovery

- **Real-Time Seat & Catalog Updates (`GET /api/stream`)**: An in-process Server-Sent Events stream (`backend/app/services/live.py`, `frontend/src/live.tsx`) notifies connected browsers immediately when seats are held, released, booked, or when show listings change—without exposing personal data—paired with fallback polling and slow-reader `resync`.
- **District Catalog, Cinemas & Posters**:
  - `backend/app/services/catalog_sync.py` keeps events and shows synchronized across `MOVIES`, `CONCERTS`, `SPORTS`, and `COMEDY` with failure backoff.
  - `backend/app/services/cinema_sync.py` reads real cinemas and showtimes for the 12 primary cities (`CITY_SLUGS`) plus all Indian cities in `backend/app/data/district_cities.json`, storing capacity/pricing in `cinema_showtimes` and materializing seat rows lazily on first open.
  - `backend/app/services/posters.py` persists show artwork URLs in the `poster_art` database table on top of the starter catalog in `backend/app/data/district_posters.json`.
- **Redesigned Frontend (`frontend/src/`)**: City welcome and A–Z city discovery (`WelcomePage`, `CityLanding`), domain and carousel browsing (`DiscoveryHub`, `DomainLanding`, `ShowPoster`, `ScrollStrip`), interactive theatre & stadium seat maps with seat-view preview (`SeatMap`, `StadiumBowlMap`, `SeatViewPreview`), Google OAuth / account flows (`AuthPage`, `AuthModal`), `MyTicketsPage` with cancellation deductions, `AdminConsole`, and `AuditCenter`.

---

## State Machines

### Seat State Machine (`AVAILABLE` · `HELD` · `BOOKED`)

```mermaid
stateDiagram-v2
    [*] --> AVAILABLE
    AVAILABLE --> HELD: "User places hold (~5 min TTL)"
    HELD --> BOOKED: "Payment confirmed"
    HELD --> AVAILABLE: "Hold expires (sweeper or inline) / Payment fails / Released"
```

### Booking State Machine (`PENDING` · `CONFIRMED` · `EXPIRED` · `CANCELLED`)

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> CONFIRMED: "Payment succeeds (Idempotent)"
    PENDING --> EXPIRED: "held_until <= now()"
    PENDING --> CANCELLED: "User releases hold or payment fails"
```

---

## Three Layers of Protection (Defense in Depth)

No single application bug can cause a double booking because three independent layers enforce mutual exclusion:

1. **Layer 1 — Atomic Conditional SQL Update (Optimistic)** (`backend/app/locking.py`)
   For single-seat claims (or `lock_mode="optimistic"`), the engine issues a single conditional update:
   ```sql
   UPDATE seats
   SET status = 'HELD', held_by = :user_id, held_until = :held_until, booking_id = :booking_id, version = version + 1
   WHERE show_id = :show_id
     AND id = :seat_id
     AND (status = 'AVAILABLE' OR (status = 'HELD' AND held_until <= :now));
   ```
   If `rowcount != len(seat_ids)`, another buyer claimed the seat first and the request immediately returns `409 Conflict`.

2. **Layer 2 — Deterministic Row Locking (Pessimistic)** (`backend/app/locking.py`)
   For multi-seat / group bookings (or `lock_mode="pessimistic"`), seat IDs are **sorted in ascending order** before executing `SELECT ... FROM seats WHERE show_id = :show_id AND id IN (...) ORDER BY id ASC FOR UPDATE`. Locking in canonical order prevents AB-BA deadlocks when two users select overlapping seats in opposite orders (`[A1, A2]` vs `[A2, A1]`).

3. **Layer 3 — Database Partial Unique Constraints (Last Line of Defense)** (`backend/app/models.py`)
   The `booking_seats` table enforces two partial unique indexes directly in the database engine:
   - `uq_one_active_seat_per_show`: `UNIQUE (show_id, seat_id) WHERE state IN ('HELD', 'CONFIRMED')`
   - `uq_one_confirmed_booking_per_seat`: `UNIQUE (show_id, seat_id) WHERE state = 'CONFIRMED'`

   Even if application code had a bug, the database rejects a second active hold or confirmed booking with `IntegrityError`.

---

## Architectural Trade-offs

### 1. Optimistic vs. Pessimistic Locking
| Dimension | Optimistic (`UPDATE ... WHERE`) | Pessimistic (`SELECT ... FOR UPDATE`) |
|---|---|---|
| **How it works** | Attempts conditional update without holding prior row locks; checks `rowcount`. | Acquires exclusive row locks up front in deterministic `seat_id` order. |
| **When it wins** | **Low-to-moderate contention** and **single-seat** grabs—zero lock-acquisition round trips. | **High contention** or **multi-seat group bookings** where partial-overlap aborts would waste work and risk retry storms. |
| **Failure mode** | High wasted work under extreme contention if callers blindly retry. | Lock wait queues if transactions do slow external work (mitigated by doing payment *after* committing the hold). |

### 2. Why PostgreSQL Is the Source of Truth Over Redis
- **Money and inventory require ACID guarantees**: PostgreSQL provides durable write-ahead logging, transactions, row-level locks, and unique constraints.
- **Redis is volatile & eventually consistent under failover**: Redis is ideal for **caching the seat map** (invalidated on seat state changes), **sliding-window rate limiting**, and the **virtual waiting room** queue—but never owns seat state. If Redis restarts or is bypassed, correctness is untouched.
- **Hold expiry does not depend on Redis TTL or sweeper timing**: Postgres stores `held_until`. Both the background sweeper and inline booking/read queries treat `held_until <= now()` as expired.

### 3. SQL Isolation Levels: `Read Committed` vs. `Serializable`
- **`Read Committed` (PostgreSQL default)**:
  - A naive `SELECT status FROM seats` followed by `UPDATE seats` in application code **fails** under `Read Committed` because two concurrent transactions both read `AVAILABLE` before either writes.
  - Why our implementation is safe under `Read Committed`: Layer 1 pushes the precondition into the `UPDATE ... WHERE` predicate itself (Postgres re-evaluates the `WHERE` clause against the latest committed row version after taking a row lock), Layer 2 uses `SELECT ... FOR UPDATE` (which waits for the concurrent writer and sees the newly committed row), and Layer 3 enforces uniqueness at the index level.
- **`Repeatable Read` / `Serializable`**:
  - Eliminates non-repeatable reads and write skew automatically, but under high contention `Serializable` throws serialization failures (`SQLSTATE 40001`), forcing application retry loops. Using `Read Committed` + explicit conditional updates / sorted `FOR UPDATE` locks + partial unique indexes gives predictable latency with deterministic `409 Conflict` responses and zero retry amplification.

---

## Idempotent Payments & Adversarial Webhooks

- **Payment Idempotency (`Idempotency-Key`)**: `POST /api/bookings/{booking_id}/pay` requires an `Idempotency-Key` header backed by a unique constraint on `payment_attempts.idempotency_key`. Double-clicks and network retries return the original `PaymentAttempt` (`replayed: true`) without charging or confirming twice.
- **Webhook Deduplication & Out-of-Order Guard**: `POST /api/webhooks/payment` records every gateway `event_id` in `webhook_events` (unique constraint) and tracks `sequence_no`. Duplicate deliveries return `duplicate_ignored`, stale failure events arriving after confirmation return `out_of_order_ignored`, and webhooks arriving after `held_until` return `expired_ignored`.

---

## Authentication, RBAC & Separation of Duties

AVENUE uses **HS256 JWT Bearer Authentication** (`POST /api/auth/login`, `POST /api/auth/register`) paired with **Role-Based Access Control (RBAC)** and a **dedicated Audit Center** separated from ticketing operations:

| Role | Ticketing (`hold` / `pay` / `release`) | Separate Audit Center (`/api/audit/logs`) | Admin Console (`reset`, `waiting-room`, `mock-gateway`, `users`) |
|---|---|---|---|
| `CUSTOMER` | Own bookings only (identity derived from JWT `sub`) | `403 Forbidden` | `403 Forbidden` |
| `AUDITOR` | `403 Forbidden` (read-only separation of duties) | Full read & filter access | Read-only `/api/admin/bookings`; `403` on mutations |
| `ADMIN` | `403 Forbidden` (handlers cannot buy tickets) | Full read & filter access | Full access |

- **Currency**: All ticket prices, holds, and payments are stored in **Indian Rupees paise** (`price_paise`, `total_paise`, `amount_paise`, `currency="INR"`) and formatted in `₹` (`VIP ₹4,500`, `Premium ₹2,500`, `Standard ₹1,200`).
- **Webhook Security**: `POST /api/webhooks/payment` requires `X-Webhook-Secret` header validation.

---

## Verification & Observed Results

### Test Suite (`pytest -v backend/tests`)
Verified both locally (`Python 3.11.9`, SQLite async WAL fallback mode: **52/52 tests passed in 406.54s**) and in **GitHub Actions CI** (`.github/workflows/ci.yml` against **PostgreSQL 16 + Redis 7**, with `alembic upgrade head` and `npm run build` both passing):
- **Core Concurrency, State Machine & Auth/RBAC (`test_auth_rbac.py`, `test_concurrency.py`, `test_failures.py`, `test_state_machine.py`)**:
  - `test_jwt_login_register_and_unauthenticated_rejection`: Validates `401` on missing/invalid JWTs and `CUSTOMER`-only self-registration.
  - `test_rbac_separation_of_duties_and_audit_access`: Enforces `403` across `CUSTOMER`, `AUDITOR`, and `ADMIN` boundaries, cross-user ownership checks, and separate `/api/audit/logs` access.
  - `test_1000_simultaneous_requests_same_seat_exactly_one_wins`: 1,000 concurrent JWT-authenticated requests to the same seat -> **1** `201 Created`, **999** `409 Conflict`, **0** errors, **1** DB row.
  - `test_randomized_multi_seat_contention_zero_double_bookings`: 180 concurrent overlapping multi-seat buyers with reversed ID orders -> **0** deadlocks, **0** double bookings.
  - `test_mid_transaction_crash_leaves_no_half_booked_state`: Simulated crash mid-transaction -> complete rollback, **0** orphaned records.
  - `test_duplicate_and_out_of_order_payment_webhooks`: 3x duplicate `payment.succeeded` + out-of-order `payment.failed` -> confirmed once, stale event ignored.
  - `test_database_unique_constraint_blocks_buggy_double_booking`: Direct ORM bypass attempt rejected by partial unique index (`IntegrityError`).
  - INR pricing (`₹4,500` VIP), idempotency-key replay, inline + sweeper hold expiry, ticket cancellation terms, Redis cache hit/invalidation, and virtual waiting room queuing all verified.
- **District Sync, Live Updates, Partner Listings & Hardening (`test_cinema_sync.py`, `test_district_live_sync.py`, `test_live_updates.py`, `test_listings_sync.py`, `test_production_hardening.py`, `test_sync_jobs.py`)**:
  - Real cinema parsing, lazy seat generation on first open, placeholder showtime hiding/restoration, and daily all-city scheduling.
  - Live District event updates sparing held/paid seats, domain categorization, failure backoff, and DB-backed poster persistence across restarts.
  - Privacy-preserving SSE updates (`GET /api/stream`), slow-reader `resync`, started-show cutoff, partner pull/push/HMAC webhook sync, internal cron token gating, and production-mode secret/OAuth/rate-limit checks.

### Load Benchmark (`python loadtests/run_benchmark.py`)
Executed locally against the FastAPI ASGI app in SQLite async fallback mode (`2,000` booking attempts at concurrency `100` across Show 1's 56 available seats):
- **Wall time**: `20.76s` | **Throughput**: `96.3 req/s`
- **Outcomes**: `201 Created = 56`, `409 Conflict = 1,944`, `Other = 0`
- **Latency (local SQLite single-writer fallback)**: `p50 = 994.49 ms`, `p95 = 1,265.27 ms`, `p99 = 1,455.67 ms`
- **Double-booking violations**: `0`

*(In Docker/production with PostgreSQL 16 + Redis 7, row-level MVCC locking allows parallel writes across distinct seats instead of SQLite's file-level write lock.)*

---

## Partner Listings Connector

A pluggable layer in `backend/app/listings/` that keeps AVENUE in sync with a ticketing partner's
**official API** once you have access. It ships with a `sample` provider backed by fictional
fixture data, so it runs end to end with no credentials.

- **Import (pull):** every `LISTINGS_SYNC_INTERVAL_SECONDS` (default 300) the active provider's
  full catalog is fetched. Each partner *showtime* becomes one `Show` (with its own seat map),
  keyed by `shows.external_source` + `shows.external_id`. New showtimes are added, changed ones
  updated (unsold seats are repriced; held/sold seats keep their price), and showtimes that
  disappear are marked `external_status = REMOVED`: hidden from listings and closed to new holds,
  with existing tickets untouched.
- **Publish (push):** events an admin publishes in AVENUE are sent to the partner. Only new or
  changed listings (details or availability) are re-sent, tracked in `listing_push_refs`.
- **Live updates (webhook):** `POST /api/webhooks/listings/{provider}` accepts signed change
  notifications (`X-Listings-Signature: sha256=<HMAC of body>` for the sample provider).
- **Admin:** *Organizer Console → Partner Listings Sync* shows last import/publish/webhook and a
  run log (`GET /api/admin/listings/status`, `POST /api/admin/listings/sync`).

Try it: edit `backend/app/data/partner_sample_listings.json` while the backend runs, then press
**Sync now**. Pushed listings land in `sample_partner_outbox.json`.

To plug in a real partner: subclass `ListingsProvider` (`backend/app/listings/base.py`), register
it in `backend/app/listings/registry.py`, and set `LISTINGS_PROVIDER=<key>` plus its credentials in
`.env`. Settings: `LISTINGS_PROVIDER` (`sample` | `none`), `LISTINGS_SYNC_INTERVAL_SECONDS`,
`LISTINGS_PUSH_ENABLED`, `LISTINGS_WEBHOOK_SECRET`. Schema: Alembic `0002_partner_listings`;
older local SQLite databases get the new columns automatically at startup.

## Running the Project

### Option 1: Full Stack with Docker Compose (PostgreSQL + Redis + Worker + UI + Prometheus + Grafana)
```bash
docker compose up --build
```
- **AVENUE Web UI**: `http://localhost:3000`
- **FastAPI Docs (Swagger)**: `http://localhost:8000/docs`
- **Prometheus Metrics**: `http://localhost:8000/metrics` & `http://localhost:9090`
- **Grafana**: `http://localhost:3001` (`admin` / `admin`)

### Option 2: Zero-Docker Local Development (Python + Node)
1. **Install Python dependencies** (`requirements-dev.txt` includes `pytest` and `locust`):
   ```bash
   pip install -r requirements-dev.txt
   ```
2. **Start Backend API**:
   ```bash
   .venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8000
   ```
3. **Start Frontend**:
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Open `http://localhost:5173`.

4. **Run Tests & Benchmarks**:
   ```bash
   set PYTHONPATH=backend
   .venv\Scripts\pytest.exe -v backend/tests
   .venv\Scripts\python.exe loadtests/run_benchmark.py
   ```
   Optional Locust / k6 suites are in `loadtests/locustfile.py` and `loadtests/k6_booking_load.js`.

## Deploying publicly (Render)

`render.yaml` and the root `Dockerfile` deploy AVENUE as one web service (API + website) on
Render's free tier. The Postgres database lives on [Neon](https://neon.com), whose free plan does
not expire.

1. Push this repository to GitHub (private or public).
2. In Render: **New → Blueprint**, pick the repository, and enter `DATABASE_URL` (see below) and an `ADMIN_PASSWORD` when asked.
3. Render builds the image, runs `alembic upgrade head`, and serves the site at `https://avenue-XXXX.onrender.com`.

Production mode (`ENVIRONMENT=production`) is stricter than local development:

- The app refuses to start with the default `JWT_SECRET_KEY`, `WEBHOOK_SECRET` or `LISTINGS_WEBHOOK_SECRET` (Render generates random ones).
- Demo accounts (`rahul`, `priya`, `ananya`, `admin` with their well-known passwords) are not created; only `ADMIN_USERNAME`/`ADMIN_PASSWORD`.
- The local "Continue with Google" consent screen is off. Set `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` and `OAUTH_REDIRECT_BASE_URL` to enable real Google sign-in. GitHub sign-in has been removed.
- Password reset codes are no longer shown in the API response (there is no email sending yet, so resets need an admin).
- The sign-in form hides "Continue with Google" until both Google keys are set, and "Forgot password?" until codes can be sent (`GET /api/auth/options`).

Free-tier notes: the web service sleeps after 15 minutes idle (first visit takes ~1 minute). Payments use the mock gateway.

### Database on Neon

1. Create a Neon project in the region closest to the Render service (Render's default is Oregon,
   so **AWS US West 2 (Oregon)**). Every query crosses that distance, so a far region is slow.
2. Click **Connect** and copy the connection string.
3. In Render: service -> **Environment** -> `DATABASE_URL`, paste it unchanged and save. The site
   redeploys and creates its tables on start. Pooled (`-pooler`) and direct addresses both work.

A new database starts with only the admin account, and the District sync refills the shows. To keep
existing accounts and bookings, copy them **before** step 3, while nobody is booking. Either use
**Import Data Assistant** on Neon's Projects page with Render's *External Database URL* (it copies
into a branch called `import`; take the connection string of that branch), or run, with
PostgreSQL tools at least as new as the database and Neon's direct address:

```powershell
pg_dump --format=custom --no-owner --no-acl --file avenue.dump --dbname "<Render External Database URL>"
pg_restore --no-owner --no-acl --clean --if-exists --dbname "<Neon connection string>" avenue.dump
```

Neon's free plan pauses the database until the next month after 5 GB of traffic or 100 compute
hours. The hourly timer should fit in that. Keeping the site awake around the clock would not.

### Daily District sync

While the site is awake it keeps itself in step with District: events every 15 minutes, cinemas
in the 12 main cities every 4 hours, every other city once a day (or when someone opens one whose
data is over 6 hours old), and posters hourly. The free web service sleeps when nobody visits, so
`.github/workflows/district-sync.yml` wakes it and starts whatever is due: events hourly, cinemas
every 4 hours, everything at 05:30 IST. A pass that the site falls asleep in continues at the next
call, because the time each city was last read is stored in the database.

After the first deploy, add two secrets in GitHub under **Settings -> Secrets and variables ->
Actions -> New repository secret**:

| Secret | Value |
| --- | --- |
| `SITE_URL` | The site address, e.g. `https://avenue-XXXX.onrender.com` |
| `SYNC_CRON_TOKEN` | Copy it from Render: service -> **Environment** -> `SYNC_CRON_TOKEN` |

Then run **Actions -> District sync -> Run workflow** once to check it. Without the secrets the
workflow only prints a warning. The endpoint (`POST /api/internal/sync/run?job=events|cinemas|posters|all`,
header `X-Sync-Cron-Token`) is off when `SYNC_CRON_TOKEN` is not set.

Limits to know about:

- GitHub turns scheduled workflows off after 60 days without activity in the repository. Any push,
  or **Enable workflow** on the Actions page, turns them back on.
- Scheduled workflows run only from the repository's default branch (`main`).
- GitHub Actions CI (`.github/workflows/ci.yml`) uses `actions/checkout@v6` (compatible with both SHA-1 and SHA-256 Git repositories) and installs `requirements-dev.txt` to run migrations and tests against PostgreSQL 16 + Redis 7.
- District publishes showtimes for the current day plus some advance bookings, so later days cannot
  be synced ahead of time.
- Listings and posters belong to District and the film studios. Get permission before going public.

Install dependencies with `pip install -r requirements.txt` (server) or `requirements-dev.txt` (tests, load tests).
