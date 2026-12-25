import asyncio
import logging
import math
import time
from enum import StrEnum
from urllib.parse import parse_qs, urlsplit

logger = logging.getLogger(__name__)


class SourceState(StrEnum):
    WAITING = "waiting"
    AVAILABLE = "available"
    EXPIRED = "expired"


class SongCache:
    def __init__(self) -> None:
        self.cache: dict[str, CachedSong] = {}
        self._lock = asyncio.Lock()

    async def get(self, cache_key: str | None) -> CachedSong | None:
        if cache_key is None:
            return None
        async with self._lock:
            cached_song = self.cache.get(cache_key)
            if cached_song and cached_song.state is SourceState.EXPIRED:
                logger.debug(
                    "Song cache entry expired; deleting it",
                    extra={
                        "event": "song_cache_entry_expired",
                        "cache_key": cache_key,
                    },
                )
                del self.cache[cache_key]
                return None
            if cached_song:
                logger.debug(
                    "Song cache hit for %s",
                    cache_key,
                    extra={
                        "event": "song_cache_hit",
                        "cache_key": cache_key,
                    },
                )
                return cached_song
            else:
                logger.debug(
                    "Song cache miss for %s",
                    cache_key,
                    extra={
                        "event": "song_cache_miss",
                        "cache_key": cache_key,
                    },
                )
                return None

    async def add_key(
        self, cached_song: str | None, source: CachedSong
    ) -> None:
        if cached_song is None:
            return None
        async with self._lock:
            logger.debug(
                "Added %s to song cache",
                cached_song,
                extra={
                    "event": "song_cache_entry_added",
                    "cache_key": cached_song,
                },
            )
            self.cache[cached_song] = source

    async def delete_key(self, cache_key: str | None) -> None:
        if cache_key is None:
            return None
        async with self._lock:
            key = self.cache.pop(cache_key, None)
            if not key:
                logger.debug(
                    "Song cache entry was not present for deletion: %s",
                    cache_key,
                    extra={
                        "event": "song_cache_delete_miss",
                        "cache_key": cache_key,
                    },
                )

    async def get_size(self) -> int:
        async with self._lock:
            return len(self.cache)

    async def clear_expired_songs(self) -> None:
        async with self._lock:
            for k, v in self.cache.copy().items():
                if v.state is SourceState.EXPIRED:
                    del self.cache[k]


class CachedSong:
    def __init__(self, source: str, available_at: float = 0.0) -> None:
        self.source = source
        self.available_at = available_at
        self.expiry = self.get_expiry()

    @classmethod
    def from_format(
        cls, url: object, available_at: object
    ) -> CachedSong | None:
        if not isinstance(url, str) or not url:
            return None
        try:
            timestamp = (
                float(available_at)
                if isinstance(available_at, (int, float, str))
                else 0.0
            )
        except ValueError, OverflowError:
            timestamp = 0.0
        return cls(url, timestamp if math.isfinite(timestamp) else 0.0)

    @property
    def remaining_wait(self) -> float:
        return max(0.0, self.available_at - time.time())

    @property
    def state(self) -> SourceState:
        now = time.time()
        if now >= self.expiry:
            return SourceState.EXPIRED
        if now < self.available_at:
            return SourceState.WAITING
        return SourceState.AVAILABLE

    def get_expiry(self) -> float:
        _DEFAULT_CACHE_LIFETIME_SECONDS = time.time() + 1800
        _CACHE_BUFFER = 300
        query = parse_qs(urlsplit(self.source).query)
        expiry_values = query.get("expire") or query.get("expires")
        if not bool(expiry_values):
            return _DEFAULT_CACHE_LIFETIME_SECONDS
        try:
            expiry = int(expiry_values[0])
        except ValueError:
            logger.debug(
                "Song cache expiry was not an integer",
                extra={
                    "event": "song_cache_expiry_invalid",
                    "cache_expiry_value": expiry_values[0],
                },
            )
            return _DEFAULT_CACHE_LIFETIME_SECONDS
        return expiry - _CACHE_BUFFER
