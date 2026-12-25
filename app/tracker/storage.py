"""Saves products, price history and settings to data/tracker.json."""
from __future__ import annotations

import json
import threading
import uuid

from . import config


class Store:
    def __init__(self, path=config.DATA_FILE):
        self.path = path
        self.lock = threading.RLock()
        self.products: list[dict] = []
        self.catalog_products: list[dict] = []
        self.settings: dict = dict(config.DEFAULT_SETTINGS)
        self.sites: dict = {}  # website -> the fetch method that worked last time
        self._load()

    def _load(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.products = saved.get("products", [])
        self.catalog_products = saved.get("catalog_products", [])
        self.settings.update(saved.get("settings", {}))
        self.sites = saved.get("sites", {})
        # Legacy entries were individual links. Keep each separate until a user
        # explicitly assigns links to the same named product.
        known = {link_id for group in self.catalog_products for link_id in group.get("link_ids", [])}
        migrated = False
        for link in self.products:
            if link["id"] not in known:
                self.catalog_products.append({"id": uuid.uuid4().hex[:8],
                                              "name": link.get("title") or link["url"].split("/")[2],
                                              "link_ids": [link["id"]]})
                migrated = True
        if migrated:
            self.save()

    def save(self):
        """Write to a temp file first, so a crash never leaves a half-written file."""
        with self.lock:
            self.path.parent.mkdir(exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"settings": self.settings, "sites": self.sites,
                                       "products": self.products,
                                       "catalog_products": self.catalog_products}, indent=2),
                           encoding="utf-8")
            tmp.replace(self.path)

    def get(self, product_id: str) -> dict | None:
        return next((p for p in self.products if p["id"] == product_id), None)
