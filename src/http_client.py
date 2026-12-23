"""Polite HTTP client: timeouts, retries with increasing waits, robots.txt, rate limiting.

Owner: Anas-Elsaka — API & integration lead (retries/timeouts) + Scraping & text lead (robots, delay).

Every network call of the project goes through `PoliteClient.get()`:
  * a descriptive User-Agent with a contact e-mail (config.http.user_agent);
  * a timeout on every request (config.http.timeout_seconds);
  * up to `max_retries` attempts; on 429/5xx or a network error it waits
    base * 2**(attempt-1) seconds (2, 4, 8, 16 ...) and honours a Retry-After header;
  * robots.txt is checked before the first request to each host (scrapers only);
  * a minimum delay between two requests to the same host.
If every attempt fails the error is logged and re-raised, so the stage stops
instead of silently writing a partial raw snapshot.
"""
from __future__ import annotations

import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

from .common import load_config, stage_logger

log = stage_logger("http")


class RobotsDisallowed(Exception):
    pass


class PoliteClient:
    def __init__(self, min_delay: float, respect_robots: bool = True):
        cfg = load_config()["http"]
        self.user_agent = cfg["user_agent"]
        self.timeout = cfg["timeout_seconds"]
        self.max_retries = cfg["max_retries"]
        self.backoff = cfg["backoff_base_seconds"]
        self.retry_codes = set(cfg["retry_status_codes"])
        self.min_delay = min_delay
        self.respect_robots = respect_robots
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": self.user_agent})
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self.request_count = 0

    # ---- robots.txt ---------------------------------------------------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parts = urlparse(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(host + "/robots.txt", timeout=self.timeout)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])  # robots unreachable -> treat as allowed, but log it
                log.warning("robots.txt unreachable for %s, assuming allowed", host)
            self._robots[host] = rp
            log.info("robots.txt loaded for %s", host)
        return self._robots[host].can_fetch(self.user_agent, url)

    # ---- rate limit -----------------------------------------------------
    def _wait_turn(self, url: str) -> None:
        host = urlparse(url).netloc
        last = self._last_request.get(host)
        if last is not None:
            wait = self.min_delay - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        self._last_request[host] = time.monotonic()

    # ---- GET with retries ----------------------------------------------
    def get(self, url: str, params: dict | None = None) -> requests.Response:
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._wait_turn(url)
            try:
                self.request_count += 1
                resp = self.session.get(url, params=params, timeout=self.timeout)
                if resp.status_code in self.retry_codes:
                    retry_after = resp.headers.get("Retry-After")
                    wait = float(retry_after) if retry_after and retry_after.isdigit() \
                        else self.backoff * 2 ** (attempt - 1)
                    log.warning("HTTP %s for %s (attempt %d/%d) - waiting %.0f s",
                                resp.status_code, url, attempt, self.max_retries, wait)
                    last_error = requests.HTTPError(f"HTTP {resp.status_code}")
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                return resp
            except (requests.ConnectionError, requests.Timeout) as exc:
                wait = self.backoff * 2 ** (attempt - 1)
                log.warning("%s for %s (attempt %d/%d) - waiting %.0f s",
                            type(exc).__name__, url, attempt, self.max_retries, wait)
                last_error = exc
                time.sleep(wait)
        log.error("giving up on %s after %d attempts", url, self.max_retries)
        raise RuntimeError(f"failed after {self.max_retries} attempts: {url}") from last_error
