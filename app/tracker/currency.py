"""Live exchange rates, so every price can be shown in CAD, USD or another currency.

Rates come from free public sources (no key needed), are cached in data/rates.json,
and refresh every hour. If you're offline, the last saved rates are used.
"""
from __future__ import annotations

import json
import threading
import time

import requests

from . import config

SOURCES = (
    ("https://api.frankfurter.app/latest?from=USD", lambda j: j["rates"]),       # European Central Bank
    ("https://open.er-api.com/v6/latest/USD", lambda j: j["rates"]),             # backup
)


class Rates:
    """Exchange rates with USD as the base: rates['CAD'] = how many CAD one USD buys."""

    def __init__(self, path=config.RATES_FILE):
        self.path = path
        self._lock = threading.Lock()
        self.rates: dict[str, float] = {"USD": 1.0}
        self.updated = 0.0
        self.source = ""
        self._load()

    def _load(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.rates, self.updated, self.source = saved["rates"], saved["updated"], saved.get("source", "")
        except (OSError, ValueError, KeyError):
            pass

    def refresh(self, force: bool = False) -> bool:
        """Fetch new rates if the saved ones are older than an hour. Returns True if updated."""
        if not force and time.time() - self.updated < config.RATES_MAX_AGE:
            return False
        for url, pick in SOURCES:
            try:
                response = requests.get(url, timeout=10)
                response.raise_for_status()
                rates = {k.upper(): float(v) for k, v in pick(response.json()).items()}
            except Exception:
                continue
            rates["USD"] = 1.0
            with self._lock:
                self.rates, self.updated, self.source = rates, time.time(), url.split("/")[2]
                self.path.parent.mkdir(exist_ok=True)
                self.path.write_text(json.dumps(self.snapshot()), encoding="utf-8")
            return True
        return False

    def convert(self, amount: float | None, src: str, dst: str) -> float | None:
        if amount is None or src == dst:
            return amount
        src_rate, dst_rate = self.rates.get(src.upper()), self.rates.get(dst.upper())
        if not src_rate or not dst_rate:
            return None
        return amount / src_rate * dst_rate

    def snapshot(self) -> dict:
        return {"base": "USD", "rates": self.rates, "updated": self.updated, "source": self.source}
