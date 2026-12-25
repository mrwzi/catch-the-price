"""Start the local Catch The Price server and open its browser page."""
import logging
import os
import socket
import threading
import webbrowser

from werkzeug.serving import make_server

from tracker import config, fetcher
from tracker.server import create_app
from tracker.service import Tracker


def already_running() -> bool:
    with socket.socket() as sock:
        return sock.connect_ex((config.HOST, config.PORT)) == 0


def main():
    url = f"http://{config.HOST}:{config.PORT}"
    if already_running():
        print("\n  Catch The Price is already running. Opening it in your browser.")
        webbrowser.open(url)
        return

    tracker = Tracker()
    server_ref = {}
    app = create_app(tracker, shutdown=lambda: server_ref["server"].shutdown())
    server = make_server(config.HOST, config.PORT, app, threaded=True)
    server_ref["server"] = server
    tracker.start_background()

    caps = fetcher.capabilities()
    print(f"\n  Catch The Price is running at {url}")
    print(f"  Chrome-like downloader: {'ON' if caps['chrome_like'] else 'missing'}"
          f"   Background browser: {'ON' if caps['browser'] else 'missing'}")
    print("  Use Exit app in the dashboard to stop the local server.\n")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    if os.environ.get("CTP_NO_BROWSER") != "1":
        threading.Timer(1.0, webbrowser.open, args=[url]).start()
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
