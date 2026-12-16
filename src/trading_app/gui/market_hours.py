"""Central Time market sessions and sparse status refresh scheduling."""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


CENTRAL = ZoneInfo("America/Chicago")
ACTIVE_SESSIONS = {"Overnight", "PreMarket", "Open", "After Hours"}


def _periods_for_day(day: date):
    """Yield daily (start, end, status) periods from the supplied schedule."""
    midnight = datetime.combine(day, time.min, tzinfo=CENTRAL)
    weekday = day.weekday()  # Monday is zero.

    if weekday == 6:  # Sunday
        yield midnight, midnight + timedelta(hours=20), "Closed"
        yield midnight + timedelta(hours=20), midnight + timedelta(days=1), "Overnight"
    elif weekday <= 3:  # Monday through Thursday
        yield midnight, midnight + timedelta(hours=3), "Overnight"
        yield midnight + timedelta(hours=3), midnight + timedelta(hours=8, minutes=30), "PreMarket"
        yield midnight + timedelta(hours=8, minutes=30), midnight + timedelta(hours=15), "Open"
        yield midnight + timedelta(hours=15), midnight + timedelta(hours=19), "After Hours"
        yield midnight + timedelta(hours=19), midnight + timedelta(hours=20), "Maintenance Closure"
        yield midnight + timedelta(hours=20), midnight + timedelta(days=1), "Overnight"
    elif weekday == 4:  # Friday
        yield midnight, midnight + timedelta(hours=3), "Overnight"
        yield midnight + timedelta(hours=3), midnight + timedelta(hours=8, minutes=30), "PreMarket"
        yield midnight + timedelta(hours=8, minutes=30), midnight + timedelta(hours=15), "Open"
        yield midnight + timedelta(hours=15), midnight + timedelta(hours=19), "After Hours"
        yield midnight + timedelta(hours=19), midnight + timedelta(days=1), "Closed"
    else:  # Saturday
        yield midnight, midnight + timedelta(days=1), "Closed"


def market_status(now: datetime | None = None) -> str:
    """Return the current named market session in Central Time."""
    now = (now or datetime.now(CENTRAL)).astimezone(CENTRAL)
    for offset in range(-1, 2):
        day = now.date() + timedelta(days=offset)
        for start, end, status in _periods_for_day(day):
            if start <= now < end:
                return status
    return "Closed"


def next_status_check(now: datetime | None = None):
    """Return the next session boundary or close-monitor start and its close.

    Active session closes are monitored every 30 seconds from one minute
    before the close until one minute after. Other status changes are scheduled
    directly at their boundary.
    """
    now = (now or datetime.now(CENTRAL)).astimezone(CENTRAL)
    candidates = []
    for offset in range(-1, 9):
        day = now.date() + timedelta(days=offset)
        for start, end, status in _periods_for_day(day):
            if start > now:
                candidates.append((start, None))
            if status in ACTIVE_SESSIONS and end > now:
                monitor_start = end - timedelta(minutes=1)
                candidates.append((max(now, monitor_start), end))

    return min(candidates, key=lambda item: item[0])
