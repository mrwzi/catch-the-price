"""Keep automated checks inside the test process."""

import pytest


@pytest.fixture(autouse=True)
def no_desktop_notifications(monkeypatch):
    # Price-drop tests must never create real desktop alerts for the user.
    monkeypatch.setattr("tracker.notifier.notify", lambda *_args, **_kwargs: None)
