"""Installs the optional strong page readers from inside the app (one click, no terminal)."""
from __future__ import annotations

import subprocess
import sys

PACKAGES = {
    "curl_cffi": "Chrome-like downloader",
    "playwright": "Background Edge/Chrome reader",
    "lxml": "Faster page parsing",
}


def install(report) -> list[str]:
    """Install each package on its own, so one failure doesn't block the others.
    `report(text)` receives progress lines. Returns the packages that failed."""
    failed = []
    for package, label in PACKAGES.items():
        report(f"Installing {label}…")
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", package],
            capture_output=True, text=True, timeout=600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0:
            report(f"✓ {label} installed")
        else:
            failed.append(package)
            last_line = (result.stderr or result.stdout).strip().splitlines()[-1:] or ["unknown error"]
            report(f"✗ {label} failed: {last_line[0][:140]}")
    return failed


def missing() -> list[str]:
    import importlib.util
    return [p for p in PACKAGES if importlib.util.find_spec(p) is None]


if __name__ == "__main__":  # optional command-line setup
    sys.stdout.reconfigure(errors="replace")  # old Windows consoles can't print every symbol
    if missing():
        failed = install(lambda text: print("  " + text, flush=True))
        sys.exit(1 if failed else 0)
