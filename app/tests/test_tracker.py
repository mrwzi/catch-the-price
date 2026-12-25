import time

import pytest

from tracker import fetcher
from tracker.currency import Rates
from tracker.server import create_app
from tracker.service import Tracker, deal_insight
from tracker.storage import Store


class FakeShop:
    """Stands in for real websites so tests run offline."""

    def __init__(self):
        self.price = "129.99"

    def page(self, fetcher_self, url, anchor=None):
        html = (f'<html><head><title>Test Headphones</title><script type="application/ld+json">'
                f'{{"@type":"Product","offers":{{"price":"{self.price}","priceCurrency":"USD"}}}}</script>'
                f'</head><body>In stock</body></html>')
        return fetcher.read_page(html, url, anchor)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    shop = FakeShop()
    monkeypatch.setattr(fetcher.Fetcher, "check", shop.page)
    monkeypatch.setattr("tracker.service.config.DELAY_BETWEEN_CHECKS", 0)
    rates = Rates(tmp_path / "rates.json")
    rates.rates, rates.updated = {"USD": 1.0, "CAD": 1.4}, time.time()
    tracker = Tracker(Store(tmp_path / "tracker.json"), rates)
    return tracker, create_app(tracker).test_client(), shop


def wait(tracker):
    time.sleep(0.05)
    while tracker.running:
        time.sleep(0.02)


def test_named_product_has_multiple_independent_links(setup):
    tracker, client, _ = setup
    group = client.post("/api/catalog-products", json={"name": "Headphones"}).json["catalog_product"]
    assert group["link_ids"] == []
    first = client.post(f"/api/catalog-products/{group['id']}/links",
                        json={"url": "https://shop.example.com/one"}).json["product"]
    second = client.post(f"/api/catalog-products/{group['id']}/links",
                         json={"url": "https://shop.example.com/two"}).json["product"]
    wait(tracker)
    state = client.get("/api/state").json
    assert state["catalog_products"] == [{"id": group["id"], "name": "Headphones",
                                          "link_ids": [first["id"], second["id"]]}]
    assert len(state["products"]) == 2
    reloaded = Store(tracker.store.path)
    assert reloaded.catalog_products == state["catalog_products"]
    assert all(reloaded.get(pid)["history"] for pid in (first["id"], second["id"]))


def test_legacy_links_migrate_without_mixing(tmp_path):
    path = tmp_path / "tracker.json"
    path.write_text('{"settings":{"check_time":"13:45","notify":false},"sites":{"one.example":"fast"},'
                    '"products": [{"id":"one","url":"https://one.example/p","history":[{"price":2}]},'
                    '{"id":"two","url":"https://two.example/p","history":[{"price":3}]}]}', encoding="utf-8")
    store = Store(path)
    assert len(store.catalog_products) == 2
    assert [group["link_ids"] for group in store.catalog_products] == [["one"], ["two"]]
    assert Store(path).catalog_products == store.catalog_products
    assert store.get("one")["history"] == [{"price": 2}]
    assert Store(path).settings["check_time"] == "13:45"
    assert Store(path).settings["notify"] is False
    assert Store(path).sites == {"one.example": "fast"}


def test_missing_reader_keeps_quote_without_scheduling_retries(setup, monkeypatch):
    tracker, client, _ = setup
    pid = client.post("/api/products", json={"url": "https://shop.example.com/p"}).json["product"]["id"]
    wait(tracker)
    original = tracker.store.get(pid)["price"]

    def no_reader(*_args, **_kwargs):
        raise fetcher.ReaderSetupRequired("Install the optional reader in Settings")

    monkeypatch.setattr(fetcher.Fetcher, "check", no_reader)
    client.post("/api/check", json={"id": pid})
    wait(tracker)
    item = tracker.store.get(pid)
    assert item["status"] == "setup"
    assert item["price"] == original
    assert "retry_at" not in item
    assert "Settings" in item["message"]


def test_dashboard_product_flow_in_browser(setup):
    playwright = pytest.importorskip("playwright.sync_api")
    from threading import Thread
    from werkzeug.serving import make_server

    tracker, _, _ = setup
    server = make_server("127.0.0.1", 0, create_app(tracker), threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as driver:
            browser = driver.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1100, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.get_by_role("heading", name="Overview").wait_for()
            page.locator("#overviewAdd").click()
            page.locator("#productName").fill("Test Headphones")
            page.locator("#addForm button").click()
            page.locator(".product-group[open]").wait_for()
            page.locator(".link-form input").fill("https://shop.example.com/headphones")
            page.locator(".link-form button").click()
            page.locator(".group-links .card").wait_for()
            page.locator(".card-details > summary").click()
            page.locator('button[data-act="history"]').click()
            assert page.locator("#historyModal").is_visible()
            page.locator("#historyModal [data-close]").click()
            page.locator('[data-act="target"]').click()
            page.locator("#targetInput").fill("100")
            page.locator("#targetSave").click()
            assert tracker.store.products[0]["target"] == 100
            page.locator('[data-view="overview"]').click()
            assert page.locator(".product-row").count() == 1
            page.locator("#search").fill("headphones")
            assert page.locator(".product-row").count() == 1
            page.locator(".product-row").click()
            assert page.locator(".product-group[open]").count() == 1
            page.locator("#productName").fill("Another product")
            page.locator("#addForm button").click()
            page.wait_for_function("document.querySelectorAll('.product-group').length === 2")
            page.locator(".product-group[open] > summary", has_text="Another product").wait_for()
            assert page.locator(".product-group[open]").count() == 1
            page.locator(".product-group > summary").last.click()
            assert page.locator(".product-group[open]").count() == 1
            assert "Test Headphones" in page.locator(".product-group[open] > summary").inner_text()
            if page.locator(".product-group[open] .card-details").get_attribute("open") is None:
                page.locator(".product-group[open] .card-details > summary").click()
            page.locator(".product-group[open] .card-menu > summary").click()
            page.once("dialog", lambda dialog: dialog.accept("Another product"))
            page.locator('[data-act="move"]').click()
            page.wait_for_function("document.querySelector('.product-group[open] > summary')?.innerText.includes('Another product')")
            assert tracker.store.catalog_products[-1]["link_ids"] == [tracker.store.products[0]["id"]]
            page.locator('[data-view="settings"]').click()
            assert page.get_by_role("heading", name="Settings").is_visible()
            page.locator("#checkTime").fill("10:30")
            page.locator("#checkTime").dispatch_event("change")
            page.wait_for_timeout(100)
            assert tracker.store.settings["check_time"] == "10:30"
            page.locator('[data-view="activity"]').click()
            assert page.get_by_role("heading", name="Activity").is_visible()
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator('[data-view="products"]').click()
            assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
            page.locator(".product-group").last.scroll_into_view_if_needed()
            assert page.locator(".product-group").last.is_visible()
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_last_browser_tab_close_stops_background_app(setup, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    from threading import Event, Thread
    from werkzeug.serving import make_server

    monkeypatch.setattr("tracker.server.TAB_CLOSE_GRACE_SECONDS", 0.3)
    tracker, _, _ = setup
    stopped = Event()
    server = make_server("127.0.0.1", 0, create_app(tracker, shutdown=stopped.set), threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as driver:
            browser = driver.chromium.launch(channel="msedge", headless=True)
            url = f"http://127.0.0.1:{server.server_port}/"
            first = browser.new_page()
            first.goto(url)
            first.wait_for_function("tabRegistered === true")
            first.reload()
            first.wait_for_function("tabRegistered === true")
            assert not stopped.wait(0.5)
            second = browser.new_page()
            second.goto(url)
            second.wait_for_function("tabRegistered === true")
            first.close()
            assert not stopped.wait(0.5)
            second.close()
            assert stopped.wait(2)
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=2)


def test_price_drop_and_target_are_detected(setup):
    tracker, client, shop = setup
    pid = client.post("/api/products", json={"url": "https://shop.example.com/p", "target": "110"}).json["product"]["id"]
    wait(tracker)
    assert tracker.store.get(pid)["status"] == "new"

    shop.price = "99.50"
    client.post("/api/check", json={"id": pid})
    wait(tracker)
    product = tracker.store.get(pid)
    assert product["price"] == 99.50
    assert product["status"] == "target"
    assert product["change"] == -30.49


def test_links_added_during_a_check_are_queued(setup):
    tracker, client, _ = setup
    for n in range(3):
        client.post("/api/products", json={"url": f"https://shop.example.com/{n}"})
    wait(tracker)
    assert all(p["status"] == "new" for p in tracker.store.products)


def test_bad_input_gives_friendly_errors(setup):
    _, client, _ = setup
    assert client.post("/api/products", json={"url": "not a link"}).status_code == 400
    assert client.post("/api/settings", json={"check_time": "25:99"}).status_code == 400


def test_currency_conversion(setup):
    tracker, _, _ = setup
    assert tracker.rates.convert(10, "USD", "CAD") == pytest.approx(14.0)
    assert tracker.rates.convert(14, "CAD", "USD") == pytest.approx(10.0)
    assert tracker.rates.convert(5, "XYZ", "USD") is None


def test_deal_insight():
    history = [{"time": "2026-10-0%d 09:00" % d, "price": p} for d, p in enumerate([10, 12, 11, 9], 1)]
    assert deal_insight(history)[0] == "best"
    assert deal_insight(history[:2]) == ("", "")


def test_refused_connection_gives_a_clear_message(monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionError("Connection aborted. ConnectionResetError(10054)")

    monkeypatch.setattr(fetcher, "chrome_like", None)
    monkeypatch.setattr(fetcher, "capabilities", lambda: {"chrome_like": False, "browser": False})
    f = fetcher.Fetcher()
    monkeypatch.setattr(f.session, "get", refuse)
    with pytest.raises(fetcher.ReaderSetupRequired, match="Open Settings"):
        f.check("https://shop.example.com/p")


def test_fetcher_remembers_what_worked_per_site(monkeypatch):
    page = ('<html><script type="application/ld+json">'
            '{"@type":"Product","offers":{"price":"9.99","priceCurrency":"USD"}}</script></html>')
    tried = []

    def fake_get(self, method, url):
        tried.append(method)
        return page if method == "hidden" else None

    monkeypatch.setattr(fetcher, "capabilities", lambda: {"chrome_like": True, "browser": True})
    monkeypatch.setattr(fetcher.Fetcher, "_get", fake_get)
    memory = {}
    info = fetcher.Fetcher(memory).check("https://www.shop.example.com/a")
    assert info["price"] == 9.99 and memory == {"shop.example.com": "hidden"}

    tried.clear()
    fetcher.Fetcher(memory).check("https://shop.example.com/b")
    assert tried == ["hidden"]  # went straight to what worked last time

    memory["shop.example.com"] = "window"  # migrate a saved choice from older versions
    tried.clear()
    fetcher.Fetcher(memory).check("https://shop.example.com/c")
    assert tried == ["fast", "hidden"]
    assert memory["shop.example.com"] == "hidden"


def test_browser_reader_never_opens_a_visible_window(monkeypatch, tmp_path):
    class Chromium:
        def launch_persistent_context(self, *args, **kwargs):
            assert kwargs["headless"] is True
            assert "args" not in kwargs
            return object()

    class Driver:
        chromium = Chromium()

    f = fetcher.Fetcher(profile="test-browser-profile")
    f.profile = tmp_path / "profile"
    f._playwright = Driver()
    assert f._browser() is f._context


def test_blocked_check_keeps_last_price_and_retries_later(setup, monkeypatch):
    tracker, client, shop = setup
    pid = client.post("/api/products", json={"url": "https://shop.example.com/p"}).json["product"]["id"]
    wait(tracker)

    def blocked(self, url, anchor=None):
        raise fetcher.FetchError("This shop blocked the check this time")

    monkeypatch.setattr(fetcher.Fetcher, "check", blocked)
    client.post("/api/check", json={"id": pid})
    wait(tracker)
    product = tracker.store.get(pid)
    assert product["status"] == "error"
    assert product["price"] == 129.99           # last good price is kept
    assert product["retries"] == 1 and product["retry_at"]
    assert "Trying again by itself" in product["message"]


def test_unfinished_checks_resume_on_start(setup):
    tracker, _, _ = setup
    tracker.store.products.append({"id": "old1", "url": "https://shop.example.com/x", "status": "pending",
                                   "history": [], "message": "Checking…"})
    tracker.start_background()
    wait(tracker)
    assert tracker.store.get("old1")["status"] == "new"


def test_requests_during_the_end_of_a_run_are_not_lost(setup):
    tracker, client, _ = setup
    ids = [client.post("/api/products", json={"url": f"https://shop.example.com/r{n}"}).json["product"]["id"]
           for n in range(5)]
    for _ in range(20):  # hammer the queue while runs start and finish
        tracker.check([ids[0]])
    wait(tracker)
    time.sleep(0.1)
    wait(tracker)
    assert not tracker.running and not tracker._pending
    assert all(tracker.store.get(i)["status"] in ("new", "same") for i in ids)


def test_a_frozen_page_cannot_block_the_queue(setup, monkeypatch):
    tracker, client, shop = setup

    def sometimes_freeze(self, url, anchor=None):
        if "frozen" in url:
            time.sleep(5)  # a page that never finishes
        return shop.page(self, url, anchor)

    monkeypatch.setattr(fetcher.Fetcher, "check", sometimes_freeze)
    monkeypatch.setattr("tracker.fetcher.config.CHECK_TIMEOUT", 0.3)
    bad = client.post("/api/products", json={"url": "https://shop.example.com/frozen"}).json["product"]["id"]
    good = client.post("/api/products", json={"url": "https://shop.example.com/fine"}).json["product"]["id"]
    started = time.time()
    wait(tracker)
    assert time.time() - started < 3
    assert tracker.store.get(bad)["status"] == "error"
    assert "didn't finish loading" in tracker.store.get(bad)["message"]
    assert tracker.store.get(good)["status"] == "new"
