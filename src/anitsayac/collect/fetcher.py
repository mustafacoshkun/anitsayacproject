"""Tek canlı istek noktası. Nesne yalnızca ethics gate geçilirse oluşturulabilir.

Kurallar: robots.txt kontrolü, istekler arası ≥3 sn bekleme, iletişim bilgisi içeren
User-Agent, ham yanıt önbelleği (aynı adres ikinci kez istenmez).
"""

from __future__ import annotations

import hashlib
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from anitsayac.collect.ethics_gate import check_gate, record_collection_start
from anitsayac.config import PROJECT_ROOT, Settings

MIN_DELAY_SECONDS = 3.0


class RobotsDisallowedError(RuntimeError):
    pass


class GatedFetcher:
    def __init__(self, settings: Settings, cache_dir: Path | None = None, timeout: float = 30) -> None:
        cache_dir = cache_dir or PROJECT_ROOT / "data" / "raw" / "http_cache"
        check_gate(settings, raw_dir=cache_dir)  # onay + şifreli disk yoksa burada durur
        self.settings = settings
        self.cache_dir = cache_dir
        self.delay = max(settings.scraper.delay_seconds, MIN_DELAY_SECONDS)
        self.user_agent = settings.scraper.user_agent
        self.timeout = timeout
        self._last_request: dict[str, float] = {}  # alan adı başına son istek (her sitede ≥3 sn)
        self._host_locks: dict[str, threading.Lock] = {}  # paralel kullanımda bile siteye tek tek gidilir
        self._guard = threading.Lock()
        self._robots: dict[str, RobotFileParser] = {}

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / f"{hashlib.sha256(url.encode()).hexdigest()}.bin"

    def _wait(self, host: str) -> None:
        elapsed = time.monotonic() - self._last_request.get(host, 0.0)
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)

    def _raw_get(self, url: str) -> bytes:
        host = urlsplit(url).netloc
        with self._guard:
            lock = self._host_locks.setdefault(host, threading.Lock())
        with lock:
            self._wait(host)
            record_collection_start(self.settings)  # ilk canlı istekte tarih kaydı (idempotent)
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read()
            finally:
                self._last_request[host] = time.monotonic()

    def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser = RobotFileParser()
            try:
                parser.parse(self._raw_get(origin + "/robots.txt").decode("utf-8", "replace").splitlines())
            except OSError:
                parser.parse([])  # robots.txt yoksa kısıt yok
            self._robots[origin] = parser
        return self._robots[origin].can_fetch(self.user_agent, url)

    def get(self, url: str) -> bytes:
        """Önbellekte varsa oradan döner; yoksa robots.txt'ye uyarak bir kez indirir ve saklar."""
        cached = self._cache_path(url)
        if cached.exists():
            return cached.read_bytes()
        if not self._allowed(url):
            raise RobotsDisallowedError(url)
        body = self._raw_get(url)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(body)
        return body
