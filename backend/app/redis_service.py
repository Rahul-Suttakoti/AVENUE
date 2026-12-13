"""Redis support layer: seat-map cache, sliding-window rate limiter, and virtual waiting room.

IMPORTANT: Redis NEVER decides who owns a seat. PostgreSQL is the sole source of truth.
If Redis is unconfigured or unreachable, caching/rate-limiting degrade gracefully without
affecting booking correctness.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass

from redis import asyncio as aioredis

from app.config import get_settings
from app.services.live import publish


@dataclass
class RateLimitResult:
    """Result of a sliding-window rate limit check."""

    allowed: bool
    remaining: int
    retry_after_seconds: int


@dataclass
class WaitingRoomResult:
    """Position and admission status in a show's flash-sale waiting room."""

    admitted: bool
    position: int
    queue_length: int
    active_shoppers: int


class _InMemoryStore:
    """Async in-memory fallback mirroring the subset of Redis commands we use."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._kv: dict[str, tuple[str, float]] = {}
        self._zsets: dict[str, dict[str, float]] = defaultdict(dict)

    async def get(self, key: str) -> str | None:
        async with self._lock:
            entry = self._kv.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if expires_at > 0 and time.monotonic() >= expires_at:
                del self._kv[key]
                return None
            return value

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        async with self._lock:
            expires_at = (time.monotonic() + ex) if ex else 0.0
            self._kv[key] = (value, expires_at)

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._kv.pop(key, None)
            self._zsets.pop(key, None)

    async def sliding_window_allow(
        self, key: str, now: float, window: int, limit: int
    ) -> tuple[bool, int, int]:
        async with self._lock:
            zset = self._zsets[key]
            cutoff = now - window
            expired = [member for member, ts in zset.items() if ts <= cutoff]
            for member in expired:
                del zset[member]
            count = len(zset)
            if count >= limit:
                oldest = min(zset.values()) if zset else now
                retry_after = max(1, int((oldest + window) - now) + 1)
                return False, 0, retry_after
            zset[f"{now}:{uuid.uuid4().hex[:8]}"] = now
            return True, max(0, limit - (count + 1)), 0

    async def waiting_room_heartbeat(
        self,
        active_key: str,
        queue_key: str,
        user_id: str,
        now: float,
        capacity: int,
        session_ttl: int = 120,
    ) -> WaitingRoomResult:
        async with self._lock:
            active = self._zsets[active_key]
            queue = self._zsets[queue_key]

            # Evict stale active shoppers & stale queued users
            stale_active = [u for u, exp in active.items() if exp <= now]
            for u in stale_active:
                del active[u]
            stale_queued = [u for u, ts in queue.items() if now - ts > 600]
            for u in stale_queued:
                del queue[u]

            # Promote queued users into free active slots
            ordered_queue = sorted(queue.items(), key=lambda item: item[1])
            while len(active) < capacity and ordered_queue:
                next_user, _ = ordered_queue.pop(0)
                del queue[next_user]
                active[next_user] = now + session_ttl

            if user_id in active:
                active[user_id] = now + session_ttl
                return WaitingRoomResult(
                    admitted=True,
                    position=0,
                    queue_length=len(queue),
                    active_shoppers=len(active),
                )

            if len(active) < capacity and len(queue) == 0:
                active[user_id] = now + session_ttl
                return WaitingRoomResult(
                    admitted=True,
                    position=0,
                    queue_length=0,
                    active_shoppers=len(active),
                )

            if user_id not in queue:
                queue[user_id] = now

            ordered_after = sorted(queue.items(), key=lambda item: item[1])
            pos = next((idx + 1 for idx, (u, _) in enumerate(ordered_after) if u == user_id), 1)
            return WaitingRoomResult(
                admitted=False,
                position=pos,
                queue_length=len(queue),
                active_shoppers=len(active),
            )

    async def waiting_room_leave(self, active_key: str, queue_key: str, user_id: str) -> None:
        async with self._lock:
            self._zsets[active_key].pop(user_id, None)
            self._zsets[queue_key].pop(user_id, None)


class RedisService:
    """Facade over Redis (when configured) and an async in-memory store (fallback)."""

    def __init__(self, redis_url: str | None = None) -> None:
        self._redis_url = redis_url if redis_url is not None else get_settings().redis_url
        self._client: aioredis.Redis | None = None
        self._fallback = _InMemoryStore()
        self._seat_map_versions: dict[int, int] = defaultdict(int)

    async def _get_client(self) -> aioredis.Redis | None:
        if not self._redis_url:
            return None
        if self._client is None:
            self._client = aioredis.from_url(
                self._redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _seat_map_key(show_id: int) -> str:
        return f"seatmap:show:{show_id}"

    async def get_seat_map(self, show_id: int) -> str | None:
        key = self._seat_map_key(show_id)
        client = await self._get_client()
        if client is not None:
            try:
                return await client.get(key)
            except Exception:
                pass
        return await self._fallback.get(key)

    def seat_map_version(self, show_id: int) -> int:
        """Changes whenever the show's seats do (within this process)."""
        return self._seat_map_versions[show_id]

    async def set_seat_map(
        self, show_id: int, payload_json: str, ttl_seconds: int = 15, version: int | None = None
    ) -> None:
        if version is not None and version != self._seat_map_versions[show_id]:
            return  # A seat changed while this map was being read: don't cache the old one.
        key = self._seat_map_key(show_id)
        client = await self._get_client()
        if client is not None:
            try:
                await client.set(key, payload_json, ex=ttl_seconds)
                return
            except Exception:
                pass
        await self._fallback.set(key, payload_json, ex=ttl_seconds)

    async def invalidate_seat_map(self, show_id: int) -> None:
        """Drop the cached map after a committed seat change and tell open pages about it."""
        self._seat_map_versions[show_id] += 1
        key = self._seat_map_key(show_id)
        client = await self._get_client()
        if client is not None:
            try:
                await client.delete(key)
            except Exception:
                pass
        await self._fallback.delete(key)
        publish("seats", show_id=show_id)

    async def check_rate_limit(
        self, subject: str, max_requests: int, window_seconds: int
    ) -> RateLimitResult:
        key = f"ratelimit:{subject}"
        now = time.time()
        client = await self._get_client()
        if client is not None:
            try:
                pipe = client.pipeline()
                cutoff = now - window_seconds
                member = f"{now}:{uuid.uuid4().hex[:8]}"
                pipe.zremrangebyscore(key, 0, cutoff)
                pipe.zcard(key)
                pipe.zadd(key, {member: now})
                pipe.expire(key, window_seconds + 5)
                _, current_count, _, _ = await pipe.execute()
                if current_count >= max_requests:
                    # Remove the optimistic entry we just added
                    await client.zrem(key, member)
                    return RateLimitResult(
                        allowed=False,
                        remaining=0,
                        retry_after_seconds=max(1, window_seconds // 4),
                    )
                return RateLimitResult(
                    allowed=True,
                    remaining=max(0, max_requests - (current_count + 1)),
                    retry_after_seconds=0,
                )
            except Exception:
                pass

        allowed, remaining, retry_after = await self._fallback.sliding_window_allow(
            key, now, window_seconds, max_requests
        )
        return RateLimitResult(allowed=allowed, remaining=remaining, retry_after_seconds=retry_after)

    async def waiting_room_status(
        self, show_id: int, user_id: str, capacity: int
    ) -> WaitingRoomResult:
        active_key = f"waiting:active:{show_id}"
        queue_key = f"waiting:queue:{show_id}"
        now = time.time()
        session_ttl = 120

        client = await self._get_client()
        if client is not None:
            try:
                await client.zremrangebyscore(active_key, 0, now)
                await client.zremrangebyscore(queue_key, 0, now - 600)

                active_count = await client.zcard(active_key)
                if active_count < capacity:
                    popped = await client.zpopmin(queue_key, capacity - active_count)
                    for next_user, _ in popped:
                        await client.zadd(active_key, {next_user: now + session_ttl})

                is_active = await client.zscore(active_key, user_id)
                if is_active is not None:
                    await client.zadd(active_key, {user_id: now + session_ttl})
                    return WaitingRoomResult(
                        admitted=True,
                        position=0,
                        queue_length=await client.zcard(queue_key),
                        active_shoppers=await client.zcard(active_key),
                    )

                active_count = await client.zcard(active_key)
                queue_len = await client.zcard(queue_key)
                if active_count < capacity and queue_len == 0:
                    await client.zadd(active_key, {user_id: now + session_ttl})
                    return WaitingRoomResult(
                        admitted=True,
                        position=0,
                        queue_length=0,
                        active_shoppers=active_count + 1,
                    )

                existing_rank = await client.zrank(queue_key, user_id)
                if existing_rank is None:
                    await client.zadd(queue_key, {user_id: now})
                    existing_rank = await client.zrank(queue_key, user_id) or 0
                return WaitingRoomResult(
                    admitted=False,
                    position=int(existing_rank) + 1,
                    queue_length=await client.zcard(queue_key),
                    active_shoppers=active_count,
                )
            except Exception:
                pass

        return await self._fallback.waiting_room_heartbeat(
            active_key, queue_key, user_id, now, capacity, session_ttl
        )

    async def waiting_room_leave(self, show_id: int, user_id: str) -> None:
        active_key = f"waiting:active:{show_id}"
        queue_key = f"waiting:queue:{show_id}"
        client = await self._get_client()
        if client is not None:
            try:
                await client.zrem(active_key, user_id)
                await client.zrem(queue_key, user_id)
            except Exception:
                pass
        await self._fallback.waiting_room_leave(active_key, queue_key, user_id)


_redis_service: RedisService | None = None


def get_redis_service() -> RedisService:
    """Return singleton RedisService."""
    global _redis_service
    if _redis_service is None:
        _redis_service = RedisService()
    return _redis_service
