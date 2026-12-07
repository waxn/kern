"""The user's own day and time.

The browser sends its IANA time zone (``Intl.DateTimeFormat().resolvedOptions().timeZone``) as the
"timezone" setting. Dates the server decides on its own (ticking a recurring checklist item,
formula today()/now(), the agenda, the assistant's "Today is" line) use it, so a user eight hours
behind UTC does not get tomorrow's date in the evening. Without the setting, or with one the
server does not know, the server's time zone is used.
"""
import datetime as dt
import zoneinfo

from django.utils import timezone

SETTING_KEY = "timezone"


def valid_timezone(name) -> bool:
    """True for a time zone name zoneinfo knows ("Europe/Berlin", "UTC"), False for anything else."""
    if not isinstance(name, str) or not name or len(name) > 64:
        return False
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, TypeError, OSError):
        return False
    return True


def user_tz() -> dt.tzinfo:
    """The signed-in user's time zone (the "timezone" setting), else the server's."""
    from .models import Setting
    name = Setting.objects.filter(key=SETTING_KEY).values_list("value", flat=True).first()
    if valid_timezone(name):
        return zoneinfo.ZoneInfo(name)
    return timezone.get_current_timezone()


def user_now(tz: dt.tzinfo | None = None) -> dt.datetime:
    """Now, as an aware datetime in the user's time zone."""
    return timezone.now().astimezone(tz or user_tz())


def user_today(tz: dt.tzinfo | None = None) -> dt.date:
    """The date it is for the user right now."""
    return user_now(tz).date()
