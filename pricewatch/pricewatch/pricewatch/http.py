"""HTTP client with protection against blocking and excessive request rates.

* rotation of header sets (User-Agent + consistent Accept-Language, etc.);
* per-host delay with jitter + adaptive slow-down after 403/429/503;
* retries with exponential backoff, honouring Retry-After;
* timeouts and network errors become FetchError (the polling cycle never crashes);
* circuit breaker: a host that keeps failing is left alone for a while;
* optional proxy rotation.
"""
from __future__ import annotations

import email.utils
import gzip
import http.client
import logging
import random
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional
from urllib.parse import urlparse

from .config import HttpSettings

log = logging.getLogger("pricewatch.http")

PROFILES = [
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36",
     "Accept-Language": "en-US,en;q=0.9"},
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
     "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5"},
    {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                   "Version/17.4 Safari/605.1.15",
     "Accept-Language": "en-GB,en;q=0.8"},
    {"User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/123.0.0.0 Mobile Safari/537.36",
     "Accept-Language": "ru-RU,ru;q=0.8,en-US;q=0.5"},
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0",
     "Accept-Language": "de-DE,de;q=0.9,en;q=0.6"},
]
LANGS = ["en-US,en;q=0.9", "ru-RU,ru;q=0.9,en;q=0.8", "de-DE,de;q=0.9,en;q=0.7"]
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Encoding": "gzip",
}


class FetchError(Exception):
    def __init__(self, message: str, retriable: bool = False,
                 status: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retriable = retriable
        self.status = status
        self.retry_after = retry_after


class HttpClient:
    def __init__(self, cfg: HttpSettings,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 rng: Optional[random.Random] = None):
        self.cfg = cfg
        self.sleep = sleep
        self.clock = clock
        self.rng = rng or random.Random()
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}         # when the last slot for the host was reserved
        self._penalty: dict[str, float] = {}      # adaptive extra delay
        self._fails: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._openers: dict[Optional[str], urllib.request.OpenerDirector] = {}
        self._last_profile = -1

    # ---------- public API ----------
    def get(self, url: str, headers: Optional[dict] = None) -> str:
        host = urlparse(url).netloc.lower()
        until = self._open_until.get(host, 0.0)
        now = self.clock()
        if until > now:
            raise FetchError(f"{host}: host is paused for another {until - now:.0f}s "
                             f"(too many consecutive failures)")

        attempts = self.cfg.max_retries + 1
        err: Optional[FetchError] = None
        for attempt in range(1, attempts + 1):
            self._throttle(host)
            try:
                body = self._request(url, headers)
            except FetchError as e:
                err = e
                if e.status in (403, 429, 503):
                    self._bump(host)
                if not e.retriable or attempt == attempts:
                    break
                if e.retry_after is not None:
                    delay = e.retry_after
                else:
                    delay = min(self.cfg.backoff_max, self.cfg.backoff_base ** attempt) \
                        * self.rng.uniform(0.7, 1.3)
                log.warning("%s: %s; retry %d/%d in %.1fs", host, e, attempt, attempts - 1, delay)
                self.sleep(delay)
                continue
            self._relax(host)
            self._fails[host] = 0
            return body

        self._fails[host] = self._fails.get(host, 0) + 1
        if self._fails[host] >= self.cfg.breaker_threshold:
            self._open_until[host] = self.clock() + self.cfg.breaker_cooldown
            self._fails[host] = 0
            log.error("%s: %d consecutive failures; pausing for %.0fs", host, self.cfg.breaker_threshold,
                      self.cfg.breaker_cooldown)
        assert err is not None
        raise err

    # ---------- internals ----------
    def _profile(self) -> dict:
        if self.cfg.user_agents:
            return {"User-Agent": self.rng.choice(self.cfg.user_agents),
                    "Accept-Language": self.rng.choice(LANGS)}
        choices = [i for i in range(len(PROFILES)) if i != self._last_profile]
        self._last_profile = self.rng.choice(choices)
        return PROFILES[self._last_profile]

    def _throttle(self, host: str) -> None:
        with self._lock:
            now = self.clock()
            gap = self.rng.uniform(self.cfg.min_delay, max(self.cfg.min_delay, self.cfg.max_delay)) \
                + self._penalty.get(host, 0.0)
            wait = self._last.get(host, float("-inf")) + gap - now
            self._last[host] = now + max(wait, 0.0)   # reserve the slot
        if wait > 0:
            log.debug("%s: waiting %.2fs", host, wait)
            self.sleep(wait)

    def _bump(self, host: str) -> None:
        cur = self._penalty.get(host, 0.0)
        self._penalty[host] = min(self.cfg.backoff_max, max(1.0, self.cfg.min_delay, cur * 2))

    def _relax(self, host: str) -> None:
        cur = self._penalty.get(host, 0.0) / 2
        self._penalty[host] = cur if cur > 0.1 else 0.0

    def _opener(self, proxy: Optional[str]) -> urllib.request.OpenerDirector:
        if proxy not in self._openers:
            handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
            self._openers[proxy] = urllib.request.build_opener(*handlers)
        return self._openers[proxy]

    def _retry_after(self, headers) -> Optional[float]:
        value = headers.get("Retry-After") if headers else None
        if not value:
            return None
        try:
            secs = float(value)
        except ValueError:
            try:
                dt = email.utils.parsedate_to_datetime(value)
                secs = dt.timestamp() - time.time()
            except (TypeError, ValueError):
                return None
        return max(0.0, min(secs, self.cfg.max_retry_after))

    def _request(self, url: str, extra: Optional[dict]) -> str:
        headers = {**BASE_HEADERS, **self._profile(), **(extra or {})}
        req = urllib.request.Request(url, headers=headers)
        proxy = self.rng.choice(self.cfg.proxies) if self.cfg.proxies else None
        try:
            with self._opener(proxy).open(req, timeout=self.cfg.timeout) as resp:
                raw = resp.read(self.cfg.max_bytes + 1)
                encoding = (resp.headers.get("Content-Encoding") or "").lower()
                charset = resp.headers.get_content_charset() or "utf-8"
            if len(raw) > self.cfg.max_bytes:
                raise FetchError("response is too large", retriable=False)
            if "gzip" in encoding:
                raw = gzip.decompress(raw)
        except urllib.error.HTTPError as e:
            retriable = e.code in (408, 425, 429) or e.code >= 500
            retry_after = self._retry_after(e.headers)
            e.close()
            raise FetchError(f"HTTP {e.code}", retriable, e.code, retry_after) from None
        except (TimeoutError, socket.timeout):
            raise FetchError(f"timeout after {self.cfg.timeout:g}s", retriable=True) from None
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise FetchError(f"timeout after {self.cfg.timeout:g}s", retriable=True) from None
            raise FetchError(f"network error: {e.reason}", retriable=True) from None
        except (ConnectionError, http.client.HTTPException, OSError) as e:
            raise FetchError(f"network error: {e}", retriable=True) from None
        return raw.decode(charset, errors="replace")
