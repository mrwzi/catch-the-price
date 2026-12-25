"""The tracker itself: checks products in a background queue, compares with the last
check, works out what changed, and sends live updates to the browser."""
from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from datetime import datetime, timedelta

from . import config, fetcher, notifier
from .currency import Rates
from .parser import currency_of, make_anchor, parse_price
from .storage import Store

ALL = "*"


def fmt(amount: float | None, currency: str = "") -> str:
    return f"{amount:,.2f} {currency}".strip() if amount is not None else "—"


def deal_insight(history: list[dict]) -> tuple[str, str]:
    """('best' | 'good' | 'high' | 'normal' | '', a short sentence) from the price history."""
    prices = [h["price"] for h in history if h.get("price")]
    if len(prices) < 3:
        return "", ""
    now, low, avg = prices[-1], min(prices), sum(prices) / len(prices)
    since = history[0]["time"][:10]
    if now <= low and now < max(prices):
        return "best", f"Lowest price since {since}"
    diff = (now - avg) / avg * 100
    if diff <= -5:
        return "good", f"{-diff:.0f}% below its usual price"
    if diff >= 5:
        return "high", f"{diff:.0f}% above its usual price, maybe wait"
    return "normal", "Around its usual price"


class EventBus:
    """Pushes live updates to every open browser tab (Server-Sent Events)."""

    def __init__(self):
        self._listeners: list[queue.Queue] = []

    def emit(self, kind: str, **data):
        message = json.dumps({"type": kind, "time": datetime.now().strftime("%H:%M:%S"), **data})
        for listener in list(self._listeners):
            listener.put(message)

    def stream(self):
        listener = queue.Queue()
        self._listeners.append(listener)
        try:
            yield f"data: {json.dumps({'type': 'hello'})}\n\n"
            while True:
                try:
                    yield f"data: {listener.get(timeout=20)}\n\n"
                except queue.Empty:
                    yield ": keep-alive\n\n"
        finally:
            self._listeners.remove(listener)


class Tracker:
    def __init__(self, store: Store | None = None, rates: Rates | None = None):
        self.store = store or Store()
        self.rates = rates or Rates()
        self.events = EventBus()
        self._pending: set[str] = set()
        self._running = False

    # ------------------------------------------------------------ views

    @property
    def running(self) -> bool:
        return self._running

    def public(self, p: dict) -> dict:
        """What the browser gets for one product (no internal fields)."""
        history = p.get("history", [])
        prices = [h["price"] for h in history if h.get("price")]
        deal, insight = deal_insight(history)
        hidden = ("history", "candidates", "anchor")
        return {**{k: v for k, v in p.items() if k not in hidden},
                "history": [{"time": h["time"], "price": h.get("price")} for h in history[-90:]],
                "low": min(prices) if prices else None,
                "high": max(prices) if prices else None,
                "picked": bool(p.get("anchor")),
                "choices": len(p.get("candidates") or []),
                "deal": deal, "insight": insight}

    def next_check(self) -> datetime:
        s = self.store.settings
        hour, minute = map(int, s["check_time"].split(":"))
        now = datetime.now()
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now or s.get("last_auto") == now.strftime("%Y-%m-%d"):
            due += timedelta(days=1)
        return due

    # ------------------------------------------------------------ products

    def add(self, url: str, target=None) -> dict:
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("Please paste a full link starting with https://")
        if any(p["url"] == url for p in self.store.products):
            raise ValueError("That link is already on your list")
        product = {"id": uuid.uuid4().hex[:8], "url": url, "title": "", "target": parse_price(target),
                   "added": datetime.now().strftime("%Y-%m-%d"), "status": "pending",
                   "message": "Checking…", "history": []}
        with self.store.lock:
            self.store.products.append(product)
            self.store.save()
        if not self.check([product["id"]]):
            self.events.emit("log", text="New link queued, it will be checked next")
        return product

    def remove(self, product_id: str):
        with self.store.lock:
            self.store.products = [p for p in self.store.products if p["id"] != product_id]
            self.store.save()

    def set_target(self, product_id: str, target) -> dict | None:
        product = self.store.get(product_id)
        if product:
            product["target"] = parse_price(target)
            self.store.save()
        return product

    def pick_price(self, product_id: str, index: int) -> dict:
        """The user says which of the prices on the page is the real one."""
        product = self.store.get(product_id)
        choices = (product or {}).get("candidates") or []
        if not product or not 0 <= index < len(choices):
            raise ValueError("Check the product first, then pick a price")
        choice = choices[index]
        with self.store.lock:
            product.update(anchor=make_anchor(choice, index), price=choice["value"], method="your pick",
                           currency=currency_of(choice["raw"], product["url"]) or product.get("currency", ""),
                           status="new", change=None, change_pct=None)
            product["message"] = f"Now tracking {fmt(product['price'], product['currency'])} (your pick)"
            if product.get("history"):  # older entries were a different number on the page
                product["history"] = [{**product["history"][-1], "price": choice["value"]}]
            self.store.save()
        self.events.emit("result", id=product_id, level="new", text=product["message"], product=self.public(product))
        return product

    # ------------------------------------------------------------ checking

    def check(self, ids: list[str] | None = None) -> bool:
        """Check some products (or all). Returns False if they were queued behind a running check."""
        with self.store.lock:
            self._pending.update(ids or [ALL])
            if self._running:
                return False
            self._running = True
        threading.Thread(target=self._worker, daemon=True).start()
        return True

    def _worker(self):
        checked = changed = 0
        browser = fetcher.SafeFetcher(self.store.sites)  # one browser per run, with a time limit per product
        try:
            while True:
                with self.store.lock:
                    if not self._pending:
                        self._running = False  # cleared under the same lock check() uses: no lost requests
                        break
                    wanted, self._pending = self._pending, set()
                batch = [p for p in self.store.products if ALL in wanted or p["id"] in wanted]
                if not batch:
                    continue
                self.events.emit("start", count=len(batch))
                for n, product in enumerate(batch):
                    if n:
                        time.sleep(config.DELAY_BETWEEN_CHECKS)
                    if self._check_one(browser, product) in ("down", "up", "target"):
                        changed += 1
                    checked += 1
        finally:
            browser.close()
            with self.store.lock:
                self._running = False
            self.events.emit("done", changed=changed, count=checked)

    def _check_one(self, browser: "fetcher.SafeFetcher", p: dict) -> str:
        self.events.emit("checking", id=p["id"])
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        try:
            info = browser.check(p["url"], p.get("anchor"))
        except fetcher.ReaderSetupRequired as exc:
            with self.store.lock:
                p.pop("retries", None)
                p.pop("retry_at", None)
            message = str(exc)
            if p.get("price"):
                message += f" (last observed price {fmt(p['price'], p.get('currency', ''))})"
            return self._finish(p, now, "setup", message)
        except fetcher.FetchError as exc:
            return self._failed(p, now, str(exc))
        except Exception as exc:  # a strange page must never stop the other checks
            return self._failed(p, now, f"Unexpected problem: {str(exc)[:80]}")

        with self.store.lock:
            p.pop("retries", None)
            p.pop("retry_at", None)
            last = p["history"][-1] if p.get("history") else None
            p.update(title=info["title"], price=info["price"], method=info["method"],
                     list_price=info.get("list_price"), discount_pct=info.get("discount_pct"),
                     in_stock=info["in_stock"], candidates=info["candidates"],
                     currency=info["currency"] or p.get("currency", ""))
            p.setdefault("history", []).append({"time": now, "price": info["price"],
                                                "in_stock": info["in_stock"], "fingerprint": info["fingerprint"]})
            p["history"] = p["history"][-config.HISTORY_LIMIT:]
            level, notes = self._compare(p, last, info)

        alert = self._should_alert(p, level)
        message = " · ".join(notes)
        result = self._finish(p, now, level, message)
        if alert:
            notifier.notify(f"{p['title'][:50]}", message)
        return result

    def _failed(self, p: dict, now: str, message: str) -> str:
        """Keep the last good price, and try again by itself a little later (up to 3 times)."""
        tries = p.get("retries", 0)
        if "not found" not in message.lower() and tries < config.MAX_RETRIES:
            when = datetime.now() + timedelta(minutes=config.RETRY_MINUTES * (tries + 1))
            p["retries"], p["retry_at"] = tries + 1, when.strftime("%Y-%m-%d %H:%M")
            message += f". Trying again by itself at {when:%H:%M}"
        else:
            p.pop("retry_at", None)
        if p.get("price"):
            message += f" (last price {fmt(p['price'], p.get('currency', ''))})"
        return self._finish(p, now, "error", message)

    def _compare(self, p: dict, last: dict | None, info: dict) -> tuple[str, list[str]]:
        cur = p["currency"]
        p["change"] = p["change_pct"] = None
        if not info["price"]:
            hint = " Open Price details to select a page price." if info["candidates"] else ""
            return "noprice", ["No clear price found on this page." + hint]
        if last is None:
            guessed = info["method"].startswith(("first price", "page element"))
            hint = ". If this is wrong, use Select page price in Price details." if guessed and len(info["candidates"]) > 1 else ""
            return "new", [f"Started tracking at {fmt(info['price'], cur)}{hint}"]

        level, notes = "same", []
        old, new = last.get("price"), info["price"]
        if old and abs(old - new) > 0.004:
            diff = new - old
            p["change"], p["change_pct"] = round(diff, 2), round(diff / old * 100, 1)
            level = "down" if diff < 0 else "up"
            notes.append(f"Price {'dropped' if diff < 0 else 'went up'}: {fmt(old)} → {fmt(new, cur)} ({diff:+,.2f})")
        if None not in (last.get("in_stock"), info["in_stock"]) and last["in_stock"] != info["in_stock"]:
            notes.append("Back in stock" if info["in_stock"] else "Now out of stock")
            if info["in_stock"] and level == "same":
                level = "stock"
        if p.get("target") and new <= p["target"]:
            notes.append(f"At or below your target {fmt(p['target'], cur)}")
            level = "target"
        return level, notes or ["No change"]

    def _should_alert(self, p: dict, level: str) -> bool:
        settings = self.store.settings
        if not settings.get("notify"):
            return False
        if level in ("target", "stock"):
            return True
        if level == "down":
            return abs(p.get("change_pct") or 0) >= float(settings.get("min_drop_pct") or 0)
        return False

    def _finish(self, p: dict, now: str, level: str, message: str) -> str:
        with self.store.lock:
            p.update(last_check=now, status=level, message=message)
            self.store.save()
        self.events.emit("result", id=p["id"], level=level, text=message, product=self.public(p))
        return level

    # ------------------------------------------------------------ background jobs

    def start_background(self):
        unfinished = [p["id"] for p in self.store.products if p.get("status") == "pending" or not p.get("last_check")]
        if unfinished:  # the app was closed in the middle of checking these
            self.check(unfinished)
        threading.Thread(target=self._scheduler, daemon=True).start()

    def _scheduler(self):
        """Daily check at the chosen time (catches up if the PC was off), and hourly rate refresh."""
        while True:
            try:
                if self.rates.refresh():
                    self.events.emit("rates", **self.rates.snapshot())
                s = self.store.settings
                hour, minute = map(int, s["check_time"].split(":"))
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if now >= due and s.get("last_auto") != today and self.store.products and not self._running:
                    s["last_auto"] = today
                    self.store.save()
                    self.events.emit("log", text="Daily check started")
                    self.check()
                stamp = now.strftime("%Y-%m-%d %H:%M")
                retry = [p["id"] for p in self.store.products
                         if p.get("status") == "error" and p.get("retry_at") and p["retry_at"] <= stamp]
                if retry and not self._running:
                    for p in self.store.products:
                        if p["id"] in retry:
                            p.pop("retry_at", None)
                    self.events.emit("log", text=f"Retrying {len(retry)} product(s) that were blocked")
                    self.check(retry)
            except Exception:
                pass
            time.sleep(30)
