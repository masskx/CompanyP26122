"""Month-end / leap-year / missing-baseline scenarios for event comparisons."""

from datetime import UTC, datetime, timedelta

import pytest

from app.maintenance.events import EventCandidate, _shift_window, comparisons_for_event
from app.stations.model import Metric
from app.timeseries.iotdb import MemoryTimeSeries


def _candidate(start: datetime, end: datetime, metric: str = Metric.DOSE_RATE.value):
    return EventCandidate(
        site_id="AS01", equipment_id="AS01-DET-01", risk_type="detector",
        event_code="detector.status", rule_id="DETECTOR-DEVICE-ALARM",
        code="detector.device_alarm", health_level="watch", status_code=1,
        status_label="H1报警", start=start, end=end, key_metric=metric)


def _write(ts: MemoryTimeSeries, start: datetime, end: datetime, value: float,
           metric: str = Metric.DOSE_RATE.value):
    t = start
    while t <= end:
        ts.data.setdefault(("AS01", "AS01-DET-01", metric), {})[
            int(t.timestamp() * 1000)] = value
        t += timedelta(seconds=60)


def test_month_end_shift_keeps_a_sensible_duration():
    start = datetime(2026, 3, 31, 3, tzinfo=UTC)
    end = datetime(2026, 4, 1, 3, tzinfo=UTC)
    a, b = _shift_window(start, end, 1)
    assert a == datetime(2026, 2, 28, 3, tzinfo=UTC)
    assert b == datetime(2026, 3, 1, 3, tzinfo=UTC)
    assert b - a == end - start


def test_leap_day_shift_one_year():
    start = datetime(2024, 2, 29, 3, tzinfo=UTC)
    end = datetime(2024, 3, 1, 3, tzinfo=UTC)
    a, b = _shift_window(start, end, 12)
    assert a == datetime(2023, 2, 28, 3, tzinfo=UTC)
    assert b == datetime(2023, 3, 1, 3, tzinfo=UTC)


def test_month_with_30_days_shift():
    start = datetime(2026, 5, 31, 3, tzinfo=UTC)
    end = datetime(2026, 6, 1, 3, tzinfo=UTC)
    a, _ = _shift_window(start, end, 1)
    assert a == datetime(2026, 4, 30, 3, tzinfo=UTC)


@pytest.mark.anyio
async def test_comparisons_current_last_month_last_year():
    ts = MemoryTimeSeries()
    start = datetime(2026, 12, 2, 3, tzinfo=UTC)
    end = start + timedelta(minutes=10)
    _write(ts, start, end, 0.2)
    _write(ts, datetime(2026, 11, 2, 3, tzinfo=UTC),
           datetime(2026, 11, 2, 3, 10, tzinfo=UTC), 0.1)
    _write(ts, datetime(2025, 12, 2, 3, tzinfo=UTC),
           datetime(2025, 12, 2, 3, 10, tzinfo=UTC), 0.4)
    out = await comparisons_for_event(ts, _candidate(start, end))
    assert out["current"]["mean"] == pytest.approx(0.2)
    assert out["last_month"]["mean"] == pytest.approx(0.1)
    assert out["last_year"]["mean"] == pytest.approx(0.4)
    assert out["change_percent"]["last_month"] == pytest.approx(100.0)
    assert out["change_percent"]["last_year"] == pytest.approx(-50.0)


@pytest.mark.anyio
async def test_missing_baseline_gives_null_percentages():
    ts = MemoryTimeSeries()
    start = datetime(2026, 12, 2, 3, tzinfo=UTC)
    end = start + timedelta(minutes=10)
    _write(ts, start, end, 0.2)
    out = await comparisons_for_event(ts, _candidate(start, end))
    assert out["current"]["mean"] == pytest.approx(0.2)
    assert out["last_month"] is None and out["last_year"] is None
    assert out["change_percent"] == {"last_month": None, "last_year": None}


@pytest.mark.anyio
async def test_zero_baseline_does_not_divide_by_zero():
    ts = MemoryTimeSeries()
    start = datetime(2026, 12, 2, 3, tzinfo=UTC)
    end = start + timedelta(minutes=10)
    _write(ts, start, end, 0.2)
    _write(ts, datetime(2026, 11, 2, 3, tzinfo=UTC),
           datetime(2026, 11, 2, 3, 10, tzinfo=UTC), 0.0)
    out = await comparisons_for_event(ts, _candidate(start, end))
    assert out["last_month"]["mean"] == 0.0
    assert out["change_percent"]["last_month"] is None
