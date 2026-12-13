"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder secrets that are only acceptable for local development.
_DEV_SECRETS = {
    "dev-listings-webhook-secret-change-in-prod",
    "seatguard-dev-jwt-secret-change-in-production-32bytes",
    "dev-webhook-secret-change-in-prod",
}


class Settings(BaseSettings):
    """Runtime settings for the Seat Booking System."""

    app_name: str = "AVENUE · Discover More. Experience More."
    environment: str = "development"
    currency: str = "INR"

    # Database: PostgreSQL in Docker/production; SQLite async fallback for zero-setup local dev.
    database_url: str = "sqlite+aiosqlite:///./seat_booking.db"
    db_echo: bool = False

    # Redis: Used ONLY for seat-map caching, rate limiting, and optional waiting room.
    # Never used as the source of truth for seat ownership.
    redis_url: str | None = None

    # Hold, sweeper, and automatic catalog sync configuration
    hold_ttl_seconds: int = 300  # ~5 minutes per specification
    sweeper_interval_seconds: float = 3.0
    # A random extra of up to 20% is added, so District is not read on a fixed beat.
    catalog_sync_interval_seconds: float = 900.0
    district_feed_url: str | None = None
    live_district_web_sync: bool = True
    # Cities (comma-separated) whose real cinemas and showtimes are read from District's public
    # movie pages (see app/services/cinema_sync.py). Empty turns it off.
    cinema_sync_cities: str = (
        "Bengaluru,Mumbai,Delhi NCR,Hyderabad,Pune,Chennai,Kolkata,Goa,Ahmedabad,Jaipur,"
        "Chandigarh,Lucknow"
    )
    cinema_sync_interval_hours: float = 4.0
    # A city someone is browsing right now is re-read this often instead.
    cinema_sync_active_minutes: float = 30.0
    # Also read every other city District lists (app/data/district_cities.json): once a day,
    # or when someone opens a city whose showtimes are older than the hours below.
    cinema_sync_all_cities: bool = True
    cinema_sync_other_open_hours: float = 6.0
    # Importing pauses while the disk has less free space than this.
    cinema_sync_min_free_gb: float = 1.5
    # Lets an outside timer start a sync through POST /api/internal/sync/run. Unset turns it off.
    sync_cron_token: str | None = None
    run_embedded_sweeper: bool = True

    # Partner listings connector (see app/listings/). "sample" uses local fixture data and
    # needs no credentials; set to "none" to turn the connector off.
    listings_provider: str = "sample"
    listings_sync_interval_seconds: float = 300.0
    listings_push_enabled: bool = True
    listings_webhook_secret: str = "dev-listings-webhook-secret-change-in-prod"
    listings_sample_fixture_path: str | None = None
    listings_sample_outbox_path: str = "./sample_partner_outbox.json"

    # Rate limiting (sliding window)
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 200
    rate_limit_window_seconds: int = 60

    # Seat map cache TTL
    seat_map_cache_ttl_seconds: int = 15

    # JWT Authentication & RBAC
    jwt_secret_key: str = "seatguard-dev-jwt-secret-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    # OAuth 2.0 Provider (Google only) (optional external credentials; local consent flow when unset)
    google_client_id: str | None = None
    google_client_secret: str | None = None
    oauth_redirect_base_url: str = "http://127.0.0.1:5173"

    # Mock payment webhook secret
    webhook_secret: str = "dev-webhook-secret-change-in-prod"

    # Comma-separated list of browser origins allowed by CORS ("*" for any).
    cors_origins: str = "*"

    # Demo accounts (rahul/priya/ananya/admin with well-known passwords). Defaults to on in
    # development and off everywhere else. In production, set ADMIN_PASSWORD to create the
    # first admin account instead.
    seed_demo_users: bool | None = None
    admin_username: str = "admin"
    admin_password: str | None = None

    # Built React app to serve from the API process (single-service hosting). Unset locally.
    frontend_dist_dir: str | None = None

    @property
    def is_development(self) -> bool:
        return self.environment.strip().lower() in ("development", "dev", "local", "test")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()] or ["*"]

    @model_validator(mode="after")
    def _harden_for_production(self) -> "Settings":
        # Hosting providers (Render, Neon, Heroku) hand out postgres:// URLs; use asyncpg.
        # Neon's copy button can also give the whole command: psql 'postgresql://...'
        url = self.database_url.strip().removeprefix("psql ").strip(" '\"")
        self.database_url = url
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                self.database_url = "postgresql+asyncpg://" + url[len(prefix):]
                break
        if self.seed_demo_users is None:
            self.seed_demo_users = self.is_development
        if not self.is_development:
            weak = [
                name
                for name in ("jwt_secret_key", "webhook_secret", "listings_webhook_secret")
                if getattr(self, name) in _DEV_SECRETS or len(getattr(self, name)) < 32
            ]
            if weak:
                raise ValueError(
                    "Refusing to start outside development with default or short secrets: "
                    + ", ".join(n.upper() for n in weak)
                    + ". Set each to a random value of at least 32 characters."
                )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
