"""Paths and settings in one place."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT.parent / "data"
DATA_FILE = DATA_DIR / "tracker.json"
RATES_FILE = DATA_DIR / "rates.json"

HOST = "127.0.0.1"
PORT = int(os.environ.get("CTP_PORT", "5077"))

REQUEST_TIMEOUT = 20          # seconds for a normal page download
BROWSER_TIMEOUT_MS = 30_000   # for the background browser fallback
CHECK_TIMEOUT = 90            # hard limit per product, so one frozen page can't block the queue
DELAY_BETWEEN_CHECKS = 1.0    # be polite to shops
HISTORY_LIMIT = 365           # checks kept per product
MAX_RETRIES = 3               # automatic retries after a shop blocks a check
RETRY_MINUTES = 10            # wait 10, then 20, then 30 minutes
RATES_MAX_AGE = 60 * 60       # refresh exchange rates every hour

CURRENCIES = ["USD", "CAD", "EUR", "GBP", "AUD", "INR"]

DEFAULT_SETTINGS = {
    "check_time": "09:00",
    "notify": True,
    "min_drop_pct": 0,
    "display_currency": "original",
    "last_auto": "",
}
