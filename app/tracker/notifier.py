"""Desktop pop-up notifications (Windows, macOS and Linux via plyer)."""


def notify(title: str, message: str) -> None:
    try:
        from plyer import notification
        notification.notify(title=title[:64], message=message[:250], app_name="Catch The Price", timeout=15)
    except Exception:
        pass  # notifications are a bonus, never a reason to crash
