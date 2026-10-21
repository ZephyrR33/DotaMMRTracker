from datetime import datetime, timedelta, timezone

from analytics import summarize_mmr_periods
from storage import MMRChange


def change(at, old, new):
    return MMRChange(None, at.isoformat(), old, new, new - old, 123)


def test_mmr_periods_obey_local_day_week_and_month_boundaries():
    tz = timezone(timedelta(hours=3))
    now = datetime(2026, 10, 21, 15, tzinfo=tz)
    rows = [
        change(datetime(2026, 10, 21, 1, tzinfo=tz), 2000, 2025),
        change(datetime(2026, 10, 20, 23, tzinfo=tz), 2025, 2000),
        change(datetime(2026, 10, 19, 12, tzinfo=tz), 1975, 2000),
        change(datetime(2026, 10, 1, 12, tzinfo=tz), 1950, 1975),
        change(datetime(2026, 9, 1, 12, tzinfo=tz), 1900, 1950),
    ]
    result = summarize_mmr_periods(rows, 2025, now)
    assert result.today == 25
    assert result.yesterday == -25
    assert result.last_7_days == 25
    assert result.calendar_week == 25
    assert result.calendar_month == 50
    assert result.all_time == 100
    assert result.maximum == 2025
    assert result.minimum == 1900
