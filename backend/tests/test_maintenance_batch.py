from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.config import BASE_DIR, Settings
from app.db.maintenance_cache import MemoryMaintenanceCache
from app.maintenance.actions import ActionCatalog
from app.maintenance.batch import BatchService
from app.maintenance.detect import H1, H2
from app.maintenance.events import (
    backup_mains_events,
    build_backup_event,
    build_event,
    detector_status_events,
    merge_events,
)
from app.stations.store import StationStore, load_file
from app.timeseries.iotdb import Measurement, MemoryTimeSeries

STATIONS = BASE_DIR / "data" / "stations.json"


def _measurements(dev: str, start: datetime, end: datetime,
                  spans: list[tuple[datetime, datetime, int]], metric: str,
                  value: float = 1.0) -> list[Measurement]:
    out, t = [], start
    while t < end:
        out.append(Measurement("AS01", dev, metric, t, value))
        t += timedelta(minutes=1)
    for a, b, code in spans:
        t = a
        while t <= b:
            out.append(Measurement("AS01", dev, "status", t, code))
            t += timedelta(minutes=1)
    return out


@pytest.mark.anyio
async def test_merge_h1_h2_and_cache():
    stations = load_file(STATIONS)
    st = next(s for s in stations if s.station_id == "AS01")
    dev = st.active_devices()[0].device_id
    start = datetime(2026, 12, 2, tzinfo=UTC)
    end = start + timedelta(days=1)
    spans = [(start + timedelta(hours=3), start + timedelta(hours=3, minutes=2), H1),
             (start + timedelta(hours=3, minutes=7),
              start + timedelta(hours=3, minutes=9), H2),
             (start + timedelta(hours=4), start + timedelta(hours=4, minutes=2), H1)]
    ts = MemoryTimeSeries()
    await ts.write(_measurements(dev, start, end, spans, "dose_rate"))
    s = Settings(_env_file=None, timeseries_backend="memory", stations_file=STATIONS,
                 llm_provider="none", milvus_uri=None, opengauss_dsn=None,
                 event_merge_gap_seconds=600, analysis_gap_intervals=3)
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))

    candidates = await detector_status_events(ts, st, start, end, s)
    merged = merge_events(candidates, s.event_merge_gap_seconds)
    assert len(candidates) == 3
    assert len(merged) == 2
    first, second = merged
    assert first.health_level == "inspect" and first.status_label == "H2报警"
    assert len(first.sub_intervals) == 2
    assert second.health_level == "watch" and second.status_label == "H1报警"
    assert second.start - first.end > timedelta(minutes=10)

    from zoneinfo import ZoneInfo
    for ev in merged:
        build_event(st, ev, ZoneInfo(s.analysis_timezone), catalog)
        assert ev.result and ev.result["actions"] and ev.event_id

    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([st]), ts, cache, catalog)
    batch = await service.run_window(start, end, data_cutoff=end, mqtt_watermark="123",
                                     versions={"test": 1})
    assert batch.status == "ready" and len(batch.events) == 2
    latest = await cache.latest_batch()
    assert latest is not None and latest.batch_id == batch.batch_id
    event = await cache.get_event(batch.events[0].event_id)
    assert event is not None and event.comparisons is not None


@pytest.mark.anyio
async def test_backup_mains_event_uses_voltage_as_evidence():
    stations = load_file(STATIONS)
    st = next(s for s in stations if s.station_id == "AS01")
    battery = st.backup_power_id
    assert battery is not None and st.has_backup_power
    start = datetime(2026, 12, 2, tzinfo=UTC)
    end = start + timedelta(days=1)
    ts = MemoryTimeSeries()
    measurements = []
    t = start + timedelta(hours=5)
    while t <= start + timedelta(hours=5, minutes=30):
        measurements.append(Measurement("AS01", battery, "ac_power", t, 0.0))
        measurements.append(Measurement("AS01", battery, "battery_voltage", t, 12.0))
        t += timedelta(minutes=1)
    await ts.write(measurements)
    s = Settings(_env_file=None, timeseries_backend="memory", stations_file=STATIONS,
                 llm_provider="none", milvus_uri=None, opengauss_dsn=None,
                 event_merge_gap_seconds=600, analysis_gap_intervals=3)
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))

    candidates = await backup_mains_events(ts, st, start, end, s)
    merged = merge_events(candidates, s.event_merge_gap_seconds)
    assert len(merged) == 1
    ev = merged[0]
    assert ev.risk_type == "backup_power" and ev.key_metric == "battery_voltage"
    from zoneinfo import ZoneInfo
    build_backup_event(st, ev, ZoneInfo(s.analysis_timezone), catalog)
    assert ev.result and ev.result["actions"]

    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([st]), ts, cache, catalog)
    batch = await service.run_window(start, end, data_cutoff=end, mqtt_watermark="1",
                                     versions={"test": 2})
    assert batch.status == "ready" and len(batch.events) == 1
    cached = batch.events[0]
    assert cached.risk_type == "backup_power"
    assert cached.result["voltage"]["mean"] == 12.0

    class FakeAnalyst:
        async def judge(self, evidence, candidates):
            return {"anomaly": True, "severity": "inspect", "reason": "电压趋势异常",
                    "primary_action": candidates[0]}

    cache2 = MemoryMaintenanceCache()
    service2 = BatchService(s, StationStore([st]), ts, cache2, catalog,
                            battery_analyst=FakeAnalyst())
    batch2 = await service2.run_window(start, end, data_cutoff=end, mqtt_watermark="1",
                                       versions={"test": 3})
    ev2 = batch2.events[0]
    assert ev2.health_level == "inspect"
    assert any(f["code"] == "backup.voltage_trend" for f in ev2.result["findings"])
    assert ev2.result["battery_judgement"]["anomaly"] is True
