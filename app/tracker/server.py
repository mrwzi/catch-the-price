"""The local web app: serves the page and a small JSON API."""
from __future__ import annotations

import csv
import io
import secrets
import threading
import time
from datetime import datetime

from flask import Flask, Response, jsonify, request, send_from_directory

from . import config, extras, fetcher
from .service import Tracker

TAB_CLOSE_GRACE_SECONDS = 4
TAB_STALE_SECONDS = 180


def create_app(tracker: Tracker, shutdown=None) -> Flask:
    app = Flask(__name__, static_folder=None)
    store = tracker.store
    installing = threading.Event()
    tab_key = secrets.token_urlsafe(32)
    tabs: dict[str, float] = {}
    tabs_lock = threading.Lock()
    tab_seen = threading.Event()
    stopping = threading.Event()
    empty_since: float | None = None

    def authorize_tab():
        if request.headers.get("Origin") not in (None, request.host_url.rstrip("/")):
            return False
        return body().get("key") == tab_key

    def stop_if_no_tabs():
        nonlocal empty_since
        if shutdown is None or not tab_seen.is_set() or stopping.is_set():
            return
        with tabs_lock:
            now = time.monotonic()
            for tab_id, last_seen in list(tabs.items()):
                if now - last_seen > TAB_STALE_SECONDS:
                    tabs.pop(tab_id, None)
            if tabs:
                empty_since = None
                return
            if empty_since is None:
                empty_since = now
            due = now - empty_since >= TAB_CLOSE_GRACE_SECONDS
        if due and not stopping.is_set():
            stopping.set()
            shutdown()

    if shutdown is not None:
        def watch_tabs():
            while True:
                time.sleep(10)
                stop_if_no_tabs()
        threading.Thread(target=watch_tabs, daemon=True).start()

    def body() -> dict:
        return request.get_json(silent=True) or {}

    def not_found():
        return jsonify(error="Product not found"), 404

    @app.errorhandler(ValueError)
    def bad_request(exc):
        return jsonify(error=str(exc)), 400

    # ---------------------------------------------------------- page

    @app.get("/")
    def index():
        return send_from_directory(config.WEB_DIR, "index.html")

    @app.get("/<path:name>")
    def static_files(name):
        return send_from_directory(config.WEB_DIR, name)

    # ---------------------------------------------------------- state and live updates

    @app.get("/api/state")
    def state():
        return jsonify(products=[tracker.public(p) for p in store.products],
                       catalog_products=store.catalog_products, settings=store.settings,
                       running=tracker.running, next_check=tracker.next_check().strftime("%a %d %b, %H:%M"),
                       rates=tracker.rates.snapshot(), currencies=config.CURRENCIES,
                       capabilities=fetcher.capabilities(), installing=installing.is_set(),
                       tab_key=tab_key)

    @app.post("/api/tab/open")
    def tab_open():
        nonlocal empty_since
        if not authorize_tab():
            return jsonify(error="Invalid tab session"), 403
        tab_id = body().get("id")
        if not isinstance(tab_id, str) or not 1 <= len(tab_id) <= 100:
            return jsonify(error="Invalid tab id"), 400
        with tabs_lock:
            tabs[tab_id] = time.monotonic()
            empty_since = None
            tab_seen.set()
        return jsonify(ok=True)

    @app.post("/api/tab/ping")
    def tab_ping():
        if not authorize_tab():
            return jsonify(error="Invalid tab session"), 403
        tab_id = body().get("id")
        with tabs_lock:
            if tab_id not in tabs:
                return jsonify(error="Tab not registered"), 404
            tabs[tab_id] = time.monotonic()
        return jsonify(ok=True)

    @app.post("/api/tab/close")
    def tab_close():
        nonlocal empty_since
        if not authorize_tab():
            return jsonify(error="Invalid tab session"), 403
        tab_id = body().get("id")
        with tabs_lock:
            if tab_id not in tabs:
                return jsonify(ok=True)
            tabs.pop(tab_id)
            empty = not tabs
            if empty:
                empty_since = time.monotonic()
        if empty and shutdown is not None:
            timer = threading.Timer(TAB_CLOSE_GRACE_SECONDS, stop_if_no_tabs)
            timer.daemon = True
            timer.start()
        return jsonify(ok=True)

    @app.get("/api/events")
    def events():
        return Response(tracker.events.stream(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/exit")
    def exit_app():
        # A custom header makes a cross-site form unable to stop the local app.
        if request.headers.get("X-Catch-The-Price") != "exit":
            return jsonify(error="Invalid exit request"), 403
        if request.headers.get("Origin") not in (None, f"http://{config.HOST}:{config.PORT}"):
            return jsonify(error="Invalid origin"), 403
        if shutdown is None:
            return jsonify(error="Exit is not available for this server"), 503
        threading.Thread(target=shutdown, daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/extras/install")
    def install_extras():
        if installing.is_set():
            return jsonify(ok=True, already=True)
        installing.set()

        def work():
            try:
                failed = extras.install(lambda text: tracker.events.emit("extras", text=text))
                caps = fetcher.load_extras()
                tracker.events.emit("extras", done=True, failed=failed, capabilities=caps,
                                    text="Strong page reader ready" if not failed else "Some parts could not be installed")
                retry = [p["id"] for p in store.products if p.get("status") in ("error", "pending", "noprice", "setup")]
                if retry:
                    tracker.check(retry)
            finally:
                installing.clear()

        threading.Thread(target=work, daemon=True).start()
        return jsonify(ok=True)

    @app.post("/api/rates/refresh")
    def refresh_rates():
        tracker.rates.refresh(force=True)
        return jsonify(tracker.rates.snapshot())

    # ---------------------------------------------------------- products

    @app.post("/api/catalog-products")
    def create_catalog_product():
        import uuid
        name = str(body().get("name", "")).strip()
        if not name or len(name) > 160:
            raise ValueError("Enter a product name (up to 160 characters)")
        group = {"id": uuid.uuid4().hex[:8], "name": name, "link_ids": []}
        with store.lock:
            store.catalog_products.append(group)
            store.save()
        return jsonify(catalog_product=group)

    @app.post("/api/catalog-products/<gid>/links")
    def add_catalog_link(gid):
        group = next((g for g in store.catalog_products if g["id"] == gid), None)
        if group is None:
            return not_found()
        data = body()
        link = tracker.add(data.get("url", ""), data.get("target"))
        with store.lock:
            group["link_ids"].append(link["id"])
            store.save()
        return jsonify(product=tracker.public(link))

    @app.patch("/api/catalog-products/<gid>")
    def rename_catalog_product(gid):
        group = next((g for g in store.catalog_products if g["id"] == gid), None)
        if group is None:
            return not_found()
        name = str(body().get("name", "")).strip()
        if not name or len(name) > 160:
            raise ValueError("Enter a product name (up to 160 characters)")
        with store.lock:
            group["name"] = name
            store.save()
        return jsonify(catalog_product=group)

    @app.delete("/api/catalog-products/<gid>")
    def delete_catalog_product(gid):
        group = next((g for g in store.catalog_products if g["id"] == gid), None)
        if group is None:
            return not_found()
        with store.lock:
            ids = set(group["link_ids"])
            store.products = [p for p in store.products if p["id"] not in ids]
            store.catalog_products.remove(group)
            store.save()
        return jsonify(ok=True)

    @app.post("/api/catalog-products/<gid>/move-link")
    def move_catalog_link(gid):
        group = next((g for g in store.catalog_products if g["id"] == gid), None)
        if group is None:
            return not_found()
        link_id = body().get("link_id")
        if not store.get(link_id):
            return not_found()
        with store.lock:
            for old in store.catalog_products:
                old["link_ids"] = [item for item in old["link_ids"] if item != link_id]
            group["link_ids"].append(link_id)
            store.save()
        return jsonify(ok=True)

    @app.post("/api/products")
    def add_product():
        import uuid
        data = body()
        product = tracker.add(data.get("url", ""), data.get("target"))
        with store.lock:
            store.catalog_products.append({"id": uuid.uuid4().hex[:8],
                                           "name": product["url"].split("/")[2],
                                           "link_ids": [product["id"]]})
            store.save()
        return jsonify(product=tracker.public(product))

    @app.patch("/api/products/<pid>")
    def edit_product(pid):
        product = tracker.set_target(pid, body().get("target"))
        return jsonify(product=tracker.public(product)) if product else not_found()

    @app.delete("/api/products/<pid>")
    def delete_product(pid):
        tracker.remove(pid)
        with store.lock:
            for group in store.catalog_products:
                group["link_ids"] = [item for item in group["link_ids"] if item != pid]
            store.save()
        return jsonify(ok=True)

    @app.get("/api/products/<pid>/choices")
    def choices(pid):
        product = store.get(pid)
        if not product:
            return not_found()
        return jsonify(choices=product.get("candidates") or [], current=product.get("price"))

    @app.post("/api/products/<pid>/pick")
    def pick(pid):
        index = body().get("index")
        if not isinstance(index, int):
            raise ValueError("Pick one of the prices")
        return jsonify(product=tracker.public(tracker.pick_price(pid, index)))

    @app.post("/api/check")
    def check():
        pid = body().get("id")
        started = tracker.check([pid] if pid else None)
        return jsonify(ok=True, queued=not started)

    # ---------------------------------------------------------- settings and export

    @app.post("/api/settings")
    def settings():
        data, s = body(), store.settings
        if "check_time" in data:
            new_time = datetime.strptime(data["check_time"], "%H:%M").strftime("%H:%M")  # ValueError -> 400
            if new_time != s["check_time"] and datetime.now().strftime("%H:%M") < new_time:
                s["last_auto"] = ""  # the new time is still ahead today, so run today
            s["check_time"] = new_time
        if "notify" in data:
            s["notify"] = bool(data["notify"])
        if "min_drop_pct" in data:
            s["min_drop_pct"] = max(0.0, min(90.0, float(data["min_drop_pct"] or 0)))
        if data.get("display_currency") in ["original", *config.CURRENCIES]:
            s["display_currency"] = data["display_currency"]
        store.save()
        return jsonify(settings=s, next_check=tracker.next_check().strftime("%a %d %b, %H:%M"))

    @app.get("/api/export.csv")
    def export_csv():
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["product", "url", "checked", "price", "currency", "in_stock"])
        for p in store.products:
            for h in p.get("history", []):
                writer.writerow([p.get("title"), p["url"], h["time"], h.get("price"), p.get("currency"), h.get("in_stock")])
        name = f"price-history-{datetime.now():%Y-%m-%d}.csv"
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={name}"})

    return app
