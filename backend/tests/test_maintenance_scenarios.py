"""Scenario tests for the predictive-maintenance chain.

Each test defines a deterministic series (60 s samples) and an expected outcome. These
are deliberately independent of the production IoTDB: the same scenarios can later be
replayed against a test root, but logic/API failures are found here first.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app.config import BASE_DIR, Settings
from app.db.maintenance_cache import (
    BatchRecord,
    CachedEvent,
    MemoryMaintenanceCache,
)
from app.maintenance.actions import ActionCatalog
from app.maintenance.batch import BatchService
from app.maintenance.detect import FAULT, H1, H2
from app.maintenance.events import event_id
from app.stations.store import StationStore, load_file
from app.timeseries.iotdb import Measurement, MemoryTimeSeries

STATIONS = BASE_DIR / "data" / "stations.json"
START = datetime(2026, 12, 2, tzinfo=UTC)
END = START + timedelta(days=1)
T = START + timedelta(hours=3)


def _settings(**overrides) -> Settings:
    values = dict(_env_file=None, timeseries_backend="memory", stations_file=STATIONS,
                  llm_provider="none", milvus_uri=None, opengauss_dsn=None,
                  event_merge_gap_seconds=600, analysis_gap_intervals=3)
    values.update(overrides)
    return Settings(**values)


def _station(site: str):
    return next(s for s in load_file(STATIONS) if s.station_id == site)


def _status_store(site: str, spans: list[tuple[datetime, datetime, int]],
                  *, include_normal: bool = True) -> MemoryTimeSeries:
    st = _station(site)
    dev = st.active_devices()[0].device_id
    ts = MemoryTimeSeries()
    out = []
    t = START
    while t < END:
        code = 0
        for a, b, c in spans:
            if a <= t <= b:
                code = c
                break
        if include_normal or code:
            out.append(Measurement(site, dev, "status", t, float(code)))
            out.append(Measurement(site, dev, "dose_rate", t, 0.1))
        t += timedelta(seconds=60)
    # write synchronously through the same representation as MemoryTimeSeries.write
    for m in out:
        ts.data.setdefault((m.site, m.device_id, m.metric), {})[
            int(m.time.timestamp() * 1000)] = m.value
    return ts


def _comm_store(site: str, span: tuple[datetime, datetime],
                *, status_code: int = 0) -> MemoryTimeSeries:
    st = _station(site)
    dev = st.active_devices()[0].device_id
    ts = MemoryTimeSeries()
    t = START
    while t < END:
        down = span[0] <= t <= span[1]
        ts.data.setdefault((site, dev, "status"), {})[int(t.timestamp() * 1000)] = \
            float(status_code)
        ts.data.setdefault((site, dev, "comm"), {})[int(t.timestamp() * 1000)] = \
            0.0 if down else 1.0
        ts.data.setdefault((site, dev, "dose_rate"), {})[int(t.timestamp() * 1000)] = 0.1
        t += timedelta(seconds=60)
    return ts


def _backup_store(site: str, losses: list[tuple[datetime, datetime]],
                  *, voltage_only: bool = False) -> MemoryTimeSeries:
    st = _station(site)
    battery = st.backup_power_id
    assert battery is not None
    ts = MemoryTimeSeries()
    t = START
    while t < END:
        in_loss = any(a <= t <= b for a, b in losses)
        ac = 0.0 if in_loss else 1.0
        if voltage_only:
            ac = 1.0
        # voltage falls while the station is on battery / draining
        minutes = 0
        if in_loss or voltage_only:
            minutes = max(0, int((t - START).total_seconds() // 60) % 24)
        voltage = max(10.8, 12.5 - minutes * 0.02) if (in_loss or voltage_only) else 12.5
        ts.data.setdefault((site, battery, "ac_power"), {})[
            int(t.timestamp() * 1000)] = ac
        ts.data.setdefault((site, battery, "battery_voltage"), {})[
            int(t.timestamp() * 1000)] = voltage
        t += timedelta(seconds=60)
    return ts


async def _run(ts: MemoryTimeSeries, sites: tuple[str, ...] = ("AS01",), **overrides):
    selected = [_station(site) for site in sites]
    s = _settings(**overrides)
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore(selected), ts, cache, catalog)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    return batch, cache


async def _run_window(ts: MemoryTimeSeries, start: datetime, end: datetime,
                      sites: tuple[str, ...] = ("AS01",),
                      cache: MemoryMaintenanceCache | None = None):
    selected = [_station(site) for site in sites]
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = cache or MemoryMaintenanceCache()
    service = BatchService(s, StationStore(selected), ts, cache, catalog)
    batch = await service.run_window(start, end, data_cutoff=end, mqtt_watermark="1",
                                     versions={"test": 1})
    return batch, cache


def _events(batch) -> list[dict]:
    # CachedEvent keeps comparisons next to result; the read API merges them into one JSON.
    return sorted(({**e.result, "comparisons": e.comparisons} for e in batch.events),
                  key=lambda r: r["start"])


@pytest.mark.anyio
async def test_h1_only_is_one_watch_event():
    batch, _ = await _run(_status_store("AS01", [(T, T + timedelta(minutes=5), H1)]))
    events = _events(batch)
    assert len(events) == 1
    ev = events[0]
    assert ev["status"] == "H1报警" and ev["health_level"] == "watch"
    assert ev["code"] == "detector.device_alarm"
    assert ev["start"] == T.isoformat() and ev["end"] == (T + timedelta(minutes=5)).isoformat()
    assert ev["event_id"] == event_id("AS01", "AS01-DET-01", "detector.status", T)


@pytest.mark.anyio
async def test_h2_only_is_one_inspect_event():
    batch, _ = await _run(_status_store("AS01", [(T, T + timedelta(minutes=5), H2)]))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "H2报警" and events[0]["health_level"] == "inspect"


@pytest.mark.anyio
async def test_fault_is_inspect_with_fault_code():
    batch, _ = await _run(_status_store("AS01", [(T, T + timedelta(minutes=5), FAULT)]))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "设备故障"
    assert events[0]["code"] == "detector.device_fault"
    assert events[0]["health_level"] == "inspect"


@pytest.mark.anyio
async def test_h1_to_h2_upgrade_keeps_one_inspect_event():
    spans = [(T, T + timedelta(minutes=2), H1),
             (T + timedelta(minutes=7), T + timedelta(minutes=9), H2)]
    batch, _ = await _run(_status_store("AS01", spans))
    events = _events(batch)
    assert len(events) == 1
    ev = events[0]
    assert ev["status"] == "H2报警" and ev["health_level"] == "inspect"
    assert len(ev["sub_intervals"]) == 2
    assert ev["start"] == T.isoformat()


@pytest.mark.anyio
async def test_h2_to_h1_downgrade_keeps_higher_severity():
    spans = [(T, T + timedelta(minutes=2), H2),
             (T + timedelta(minutes=7), T + timedelta(minutes=9), H1)]
    batch, _ = await _run(_status_store("AS01", spans))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "H2报警" and events[0]["health_level"] == "inspect"


@pytest.mark.anyio
@pytest.mark.parametrize("gap_minutes,expected", [(9, 1), (10, 1), (11, 2)])
async def test_merge_gap_boundary(gap_minutes: int, expected: int):
    second = T + timedelta(minutes=2 + gap_minutes)
    spans = [(T, T + timedelta(minutes=2), H1),
             (second, second + timedelta(minutes=2), H1)]
    batch, _ = await _run(_status_store("AS01", spans))
    events = _events(batch)
    assert len(events) == expected
    if expected == 2:
        assert events[0]["event_id"] != events[1]["event_id"]


@pytest.mark.anyio
async def test_separate_intervals_have_different_event_ids():
    second = T + timedelta(minutes=30)
    spans = [(T, T + timedelta(minutes=2), H1),
             (second, second + timedelta(minutes=2), H1)]
    batch, _ = await _run(_status_store("AS01", spans))
    events = _events(batch)
    assert len(events) == 2
    assert events[0]["event_id"] != events[1]["event_id"]
    assert events[0]["start"] != events[1]["start"]


@pytest.mark.anyio
async def test_status_gap_splits_event():
    spans = [(T, T + timedelta(minutes=1), H1),
             (T + timedelta(minutes=15), T + timedelta(minutes=16), H1)]
    batch, _ = await _run(_status_store("AS01", spans, include_normal=False))
    assert len(_events(batch)) == 2


@pytest.mark.anyio
async def test_event_open_at_window_start():
    batch, _ = await _run(_status_store("AS01", [(START, START + timedelta(minutes=5), H1)]))
    ev = _events(batch)[0]
    assert ev["open_at_start"] is True


@pytest.mark.anyio
async def test_event_open_at_window_end():
    last = END - timedelta(minutes=1)
    batch, _ = await _run(_status_store("AS01", [(last - timedelta(minutes=4), last, H1)]))
    ev = _events(batch)[0]
    assert ev["open_at_end"] is True


@pytest.mark.anyio
async def test_offline_status_creates_event():
    batch, _ = await _run(_status_store("AS01", [(T, T + timedelta(minutes=5), 4)]))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "设备离线"
    assert events[0]["code"] == "detector.device_offline"
    assert events[0]["health_level"] == "inspect"
    assert events[0]["actions"]


@pytest.mark.anyio
async def test_comm_fault_without_offline_status_creates_event():
    batch, _ = await _run(_comm_store("AS01", (T, T + timedelta(minutes=5))))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "通信中断"
    assert events[0]["code"] == "detector.communication_lost"
    assert events[0]["findings"][0]["metric"] == "comm"


@pytest.mark.anyio
async def test_offline_and_comm_overlap_does_not_duplicate():
    batch, _ = await _run(_comm_store("AS01", (T, T + timedelta(minutes=5)), status_code=4))
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["code"] == "detector.device_offline"


@pytest.mark.anyio
async def test_backup_mains_loss_event_and_voltage_evidence():
    loss = (T, T + timedelta(minutes=10))
    batch, _ = await _run(_backup_store("AS02", [loss]), sites=("AS02",))
    events = _events(batch)
    assert len(events) == 1
    ev = events[0]
    assert ev["risk_type"] == "backup_power" and ev["status"] == "市电丢失"
    assert ev["code"] == "backup.mains_lost"
    assert ev["voltage"]["mean"] < 12.5
    assert ev["comparisons"]["current"] is not None


@pytest.mark.anyio
async def test_backup_mains_loss_intervals_merge():
    a = (T, T + timedelta(minutes=2))
    b = (T + timedelta(minutes=7), T + timedelta(minutes=9))
    batch, _ = await _run(_backup_store("AS02", [a, b]), sites=("AS02",))
    events = _events(batch)
    assert len(events) == 1
    assert len(events[0]["sub_intervals"]) == 2


@pytest.mark.anyio
async def test_voltage_decline_with_mains_does_not_create_event_today():
    """Documented current behavior: the batch only opens backup events on ac_power=0."""
    batch, _ = await _run(_backup_store("AS02", [(T, T + timedelta(minutes=10))],
                                        voltage_only=True), sites=("AS02",))
    assert _events(batch) == []


@pytest.mark.anyio
async def test_empty_window_is_ready_with_no_events():
    batch, _ = await _run(MemoryTimeSeries())
    assert batch.status == "ready" and batch.events == []


@pytest.mark.anyio
async def test_event_limit_marks_batch_partial():
    second = T + timedelta(minutes=30)
    spans = [(T, T + timedelta(minutes=1), H1),
             (second, second + timedelta(minutes=1), H1)]
    batch, _ = await _run(_status_store("AS01", spans),
                          maintenance_batch_max_events=1)
    assert batch.status == "partial"
    assert len(batch.events) == 1
    assert "event_limit" in (batch.error or "")


class _FailingStore(MemoryTimeSeries):
    async def query(self, site, device_id, metric, start, end, limit=None):
        if site == "AS02":
            raise RuntimeError("station store failed")
        return await super().query(site, device_id, metric, start, end, limit)


@pytest.mark.anyio
async def test_one_failed_station_marks_batch_partial():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    # AS02 has no data; its query raises, which the batch records as station_failed.
    failing = _FailingStore()
    failing.data = ts.data
    batch, _ = await _run(failing, sites=("AS01", "AS02"))
    assert batch.status == "partial"
    assert len(batch.events) == 1
    assert "station_failed" in (batch.error or "")


class _FailingCache(MemoryMaintenanceCache):
    async def replace_events(self, batch_id, events):
        raise RuntimeError("cache write failed")


@pytest.mark.anyio
async def test_cache_write_failure_marks_batch_failed():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = _FailingCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    assert batch.status == "failed"
    assert "cache write failed" in (batch.error or "")


@pytest.mark.anyio
async def test_event_id_is_stable_across_recompute():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1),
                                (T + timedelta(minutes=7), T + timedelta(minutes=9), H2)])
    first, _ = await _run(ts)
    second, _ = await _run(ts)
    assert [e["event_id"] for e in _events(first)] == [e["event_id"] for e in _events(second)]
    assert _events(first)[0]["event_id"].startswith("AS01:AS01-DET-01:detector.status:")


@pytest.mark.anyio
async def test_batch_latest_running_stale_and_window_mismatch(make_client):
    client, _ = await make_client()
    cache = client.resources.maintenance_cache
    ready = BatchRecord(batch_id="ready", window_start=START, window_end=END,
                        data_cutoff=END, mqtt_watermark="1", status="ready",
                        versions={"test": 1}, created_at=datetime.now(UTC) - timedelta(minutes=5),
                        completed_at=datetime.now(UTC) - timedelta(minutes=4))
    running = BatchRecord(batch_id="running", window_start=START, window_end=END,
                          data_cutoff=END, mqtt_watermark="1", status="running",
                          versions={"test": 1}, created_at=datetime.now(UTC))
    await cache.create_batch(ready)
    await cache.create_batch(running)

    r = await client.get("/maintenance/batches/latest")
    assert r.status_code == 503 and r.json()["code"] == "batch_running"
    r = await client.get("/maintenance/batches/latest", params={"allow_stale": "true"})
    assert r.status_code == 200 and r.json()["batch_id"] == "ready"
    assert r.json()["is_stale"] is True
    cache.batches.pop("running", None)  # isolate the window-mismatch branch
    r = await client.get("/maintenance/batches/latest", params={
        "window_start": (START + timedelta(days=1)).isoformat(), "window_end": END.isoformat()})
    assert r.status_code == 409 and r.json()["code"] == "batch_stale"


@pytest.mark.anyio
async def test_event_detail_returns_curves_for_detector(make_client):
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    client, _ = await make_client(timeseries=ts)
    cache = client.resources.maintenance_cache
    dev = "AS01-DET-01"
    ev = CachedEvent(batch_id="b1", event_id=event_id("AS01", dev, "detector.status", T),
                     site_id="AS01", equipment_id=dev, risk_type="detector",
                     health_level="watch", start_time=T, end_time=T + timedelta(minutes=2),
                     result={"event_id": event_id("AS01", dev, "detector.status", T),
                             "status": "H1报警", "health_level": "watch"},
                     comparisons=None, updated_at=datetime.now(UTC))
    batch = BatchRecord(batch_id="b1", window_start=START, window_end=END,
                        data_cutoff=END, status="ready", created_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC))
    await cache.create_batch(batch)
    await cache.replace_events("b1", [ev])
    r = await client.get(f"/maintenance/events/{ev.event_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["context_series"] and body["incident_series"]
    assert body["context_series"][0]["count"] >= 1


@pytest.mark.anyio
async def test_work_order_upsert_review_and_stale_update(make_client):
    client, _ = await make_client()
    url = "http://t/internal/v1/maintenance/work-orders/e1"
    now = datetime.now(UTC)
    body = {"event_id": "e1", "site_id": "AS01", "equipment_id": "AS01-DET-01",
            "risk_type": "detector", "health_level": "watch",
            "triggered_at": now.isoformat(), "updated_at": now.isoformat()}
    r = await client.put(url, json=body)
    assert r.status_code == 200 and r.json()["result"] == "created"
    stale = {**body, "updated_at": (now - timedelta(minutes=1)).isoformat()}
    r = await client.put(url, json=stale)
    assert r.status_code == 200 and r.json()["result"] == "stale"
    r = await client.put(url + "/review", json={
        "outcome": "accurate", "comment": "已核实",
        "reviewed_at": now.isoformat(), "updated_at": now.isoformat()})
    assert r.status_code == 200 and r.json()["review"]["outcome"] == "accurate"
    r = await client.get(url)
    assert r.status_code == 200 and r.json()["status"] == "confirmed"


@pytest.mark.anyio
async def test_same_window_recompute_is_idempotent():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1),
                                (T + timedelta(minutes=7), T + timedelta(minutes=9), H2)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog)
    first = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    second = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                      versions={"test": 1})
    assert first.batch_id == second.batch_id
    assert [e.event_id for e in first.events] == [e.event_id for e in second.events]
    assert len(cache.batches) == 1


@pytest.mark.anyio
async def test_concurrent_same_window_runs_converge():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog)
    first, second = await asyncio.gather(
        service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                           versions={"test": 1}),
        service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                           versions={"test": 1}))
    assert first.batch_id == second.batch_id
    assert len(cache.batches) == 1
    latest = await cache.latest_batch()
    assert latest is not None and len(latest.events) == 1


@pytest.mark.anyio
async def test_no_batch_returns_404(make_client):
    client, _ = await make_client()
    r = await client.get("/maintenance/batches/latest")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "batch_not_ready"


@pytest.mark.anyio
async def test_work_order_path_body_mismatch_and_missing(make_client):
    client, _ = await make_client()
    now = datetime.now(UTC)
    body = {"event_id": "e2", "site_id": "AS01", "equipment_id": "AS01-DET-01",
            "risk_type": "detector", "health_level": "watch",
            "triggered_at": now.isoformat(), "updated_at": now.isoformat()}
    r = await client.put("http://t/internal/v1/maintenance/work-orders/e1", json=body)
    assert r.status_code == 422
    r = await client.get("http://t/internal/v1/maintenance/work-orders/e1")
    assert r.status_code == 404


@pytest.mark.anyio
async def test_work_order_stale_review_is_rejected(make_client):
    client, _ = await make_client()
    url = "http://t/internal/v1/maintenance/work-orders/e3"
    now = datetime.now(UTC)
    await client.put(url, json={
        "event_id": "e3", "site_id": "AS01", "equipment_id": "AS01-DET-01",
        "risk_type": "detector", "health_level": "watch",
        "triggered_at": now.isoformat(), "updated_at": now.isoformat()})
    r = await client.put(url + "/review", json={
        "outcome": "accurate", "comment": "ok", "reviewed_at": now.isoformat(),
        "updated_at": now.isoformat()})
    assert r.status_code == 200
    r = await client.put(url + "/review", json={
        "outcome": "needs_revision", "comment": "late",
        "reviewed_at": (now - timedelta(minutes=1)).isoformat(),
        "updated_at": (now - timedelta(minutes=1)).isoformat()})
    assert r.status_code == 409 and r.json()["code"] == "stale_review"


def test_event_id_long_input_is_bounded_and_deterministic():
    site = "S" * 80
    equipment = "E" * 80
    code = "C" * 80
    start = T
    a = event_id(site, equipment, code, start)
    b = event_id(site, equipment, code, start)
    assert a == b and len(a) <= 64


@pytest.mark.anyio
async def test_event_list_filters_and_paginates(make_client):
    client, _ = await make_client()
    cache = client.resources.maintenance_cache
    dev = "AS01-DET-01"
    events = []
    for i in range(3):
        start = T + timedelta(hours=i)
        events.append(CachedEvent(
            batch_id="list", event_id=event_id("AS01", dev, "detector.status", start),
            site_id="AS01", equipment_id=dev, risk_type="detector",
            health_level="watch", start_time=start, end_time=start + timedelta(minutes=1),
            result={"event_id": event_id("AS01", dev, "detector.status", start),
                    "status": "H1报警", "health_level": "watch"},
            comparisons=None, updated_at=datetime.now(UTC)))
    batch = BatchRecord(batch_id="list", window_start=START, window_end=END,
                        status="ready", created_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC))
    await cache.create_batch(batch)
    await cache.replace_events("list", events)
    r = await client.get("/maintenance/events", params={"site_id": "AS01", "limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3 and len(body["events"]) == 2
    assert body["events"][0]["event_id"] != body["events"][1]["event_id"]


def _cross_midnight_store() -> MemoryTimeSeries:
    d1 = datetime(2026, 12, 2, tzinfo=UTC)
    d2 = d1 + timedelta(days=1)
    dev = "AS01-DET-01"
    ts = MemoryTimeSeries()
    t = d1 + timedelta(hours=23, minutes=50)
    while t <= d2 + timedelta(minutes=10):
        ts.data.setdefault(("AS01", dev, "status"), {})[int(t.timestamp() * 1000)] = float(H1)
        ts.data.setdefault(("AS01", dev, "dose_rate"), {})[int(t.timestamp() * 1000)] = 0.1
        t += timedelta(seconds=60)
    return ts


@pytest.mark.anyio
async def test_cross_midnight_keeps_one_event_id_and_sub_intervals():
    ts = _cross_midnight_store()
    d1 = datetime(2026, 12, 2, tzinfo=UTC)
    d2 = d1 + timedelta(days=1)
    cache = MemoryMaintenanceCache()
    first, cache = await _run_window(ts, d1, d2, cache=cache)
    second, _ = await _run_window(ts, d2, d2 + timedelta(days=1), cache=cache)
    assert len(first.events) == 1 and first.events[0].open_at_end is True
    assert len(second.events) == 1 and second.events[0].open_at_start is True
    assert first.events[0].event_id == second.events[0].event_id
    assert second.events[0].start_time == first.events[0].start_time
    assert len(second.events[0].result["sub_intervals"]) >= 2


@pytest.mark.anyio
async def test_ready_batch_is_not_recomputed_after_late_data():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog)
    first = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    late = T + timedelta(hours=2)
    for t in (late, late + timedelta(minutes=1)):
        ts.data.setdefault(("AS01", "AS01-DET-01", "status"), {})[
            int(t.timestamp() * 1000)] = float(H1)
    second = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                      versions={"test": 1})
    assert len(first.events) == len(second.events) == 1  # current ready batch wins



@pytest.mark.anyio
async def test_multi_day_cross_window_chain_keeps_one_event_id():
    d1 = datetime(2026, 12, 2, tzinfo=UTC)
    d2 = d1 + timedelta(days=1)
    d3 = d2 + timedelta(days=1)
    dev = "AS01-DET-01"
    ts = MemoryTimeSeries()
    t = d1 + timedelta(hours=23, minutes=50)
    while t <= d3 + timedelta(minutes=10):
        ts.data.setdefault(("AS01", dev, "status"), {})[int(t.timestamp() * 1000)] = float(H1)
        ts.data.setdefault(("AS01", dev, "dose_rate"), {})[int(t.timestamp() * 1000)] = 0.1
        t += timedelta(seconds=60)
    cache = MemoryMaintenanceCache()
    first, cache = await _run_window(ts, d1, d2, cache=cache)
    second, cache = await _run_window(ts, d2, d3, cache=cache)
    third, _ = await _run_window(ts, d3, d3 + timedelta(days=1), cache=cache)
    ids = [first.events[0].event_id, second.events[0].event_id, third.events[0].event_id]
    assert len(set(ids)) == 1
    assert len(third.events[0].result["sub_intervals"]) >= 3
    assert third.events[0].start_time == first.events[0].start_time


@pytest.mark.anyio
async def test_cross_midnight_backup_event_keeps_event_id():
    d1 = datetime(2026, 12, 2, tzinfo=UTC)
    d2 = d1 + timedelta(days=1)
    battery = "AS02-BAT-01"
    ts = MemoryTimeSeries()
    t = d1 + timedelta(hours=23, minutes=50)
    while t <= d2 + timedelta(minutes=10):
        ts.data.setdefault(("AS02", battery, "ac_power"), {})[
            int(t.timestamp() * 1000)] = 0.0
        ts.data.setdefault(("AS02", battery, "battery_voltage"), {})[
            int(t.timestamp() * 1000)] = 12.0
        t += timedelta(seconds=60)
    cache = MemoryMaintenanceCache()
    first, cache = await _run_window(ts, d1, d2, sites=("AS02",), cache=cache)
    second, _ = await _run_window(ts, d2, d2 + timedelta(days=1), sites=("AS02",),
                                  cache=cache)
    assert first.events[0].event_id == second.events[0].event_id
    assert second.events[0].open_at_start is True
    assert len(second.events[0].result["sub_intervals"]) >= 2


@pytest.mark.anyio
async def test_force_recomputes_ready_batch_after_late_data():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog)
    first = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    late = T + timedelta(hours=2)
    for t in (late, late + timedelta(minutes=1)):
        ts.data.setdefault(("AS01", "AS01-DET-01", "status"), {})[
            int(t.timestamp() * 1000)] = float(H1)
    second = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                      versions={"test": 1}, force=True)
    assert len(first.events) == 1 and len(second.events) == 2
    assert first.batch_id == second.batch_id


@pytest.mark.anyio
async def test_comm_fault_without_any_status_series_creates_event():
    dev = "AS01-DET-01"
    ts = MemoryTimeSeries()
    t = T
    while t <= T + timedelta(minutes=5):
        ts.data.setdefault(("AS01", dev, "comm"), {})[int(t.timestamp() * 1000)] = 0.0
        t += timedelta(seconds=60)
    batch, _ = await _run(ts)
    events = _events(batch)
    assert len(events) == 1
    assert events[0]["status"] == "通信中断"
    assert events[0]["code"] == "detector.communication_lost"


@pytest.mark.anyio
async def test_read_api_timestamps_are_utc(make_client):
    client, _ = await make_client()
    cache = client.resources.maintenance_cache
    start = datetime(2026, 12, 2, 14, 40, tzinfo=UTC).astimezone(
        ZoneInfo("Asia/Shanghai"))
    ev = CachedEvent(batch_id="utc", event_id="AS11:AS11-DET-01:detector.status:1",
                     site_id="AS11", equipment_id="AS11-DET-01", risk_type="detector",
                     health_level="inspect", start_time=start,
                     end_time=start + timedelta(minutes=5),
                     result={"status": "设备故障", "start": start.isoformat()},
                     comparisons=None, updated_at=datetime.now(UTC))
    batch = BatchRecord(batch_id="utc", window_start=START, window_end=END,
                        status="ready", created_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC))
    await cache.create_batch(batch)
    await cache.replace_events("utc", [ev])
    body = (await client.get("/maintenance/events")).json()
    assert body["window"]["start"].endswith("+00:00")
    event = body["events"][0]
    assert event["start"].endswith("+00:00") and event["end"].endswith("+00:00")


@pytest.mark.anyio
async def test_event_detail_contract_has_frontend_fields(make_client):
    client, _ = await make_client()
    cache = client.resources.maintenance_cache
    dev = "AS01-DET-01"
    ev = CachedEvent(batch_id="contract",
                     event_id=event_id("AS01", dev, "detector.status", T),
                     site_id="AS01", equipment_id=dev, risk_type="detector",
                     health_level="inspect", start_time=T, end_time=T + timedelta(minutes=2),
                     result={"status": "H2报警", "summary": "x", "findings": [],
                             "actions": [], "limitations": [], "sub_intervals": []},
                     comparisons={"metric": "dose_rate", "current": None},
                     updated_at=datetime.now(UTC))
    batch = BatchRecord(batch_id="contract", window_start=START, window_end=END,
                        status="ready", created_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC))
    await cache.create_batch(batch)
    await cache.replace_events("contract", [ev])
    body = (await client.get(f"/maintenance/events/{ev.event_id}")).json()
    required = {"event_id", "batch_id", "site_id", "equipment_id", "risk_type",
                "health_level", "status", "start", "end", "open_at_start", "open_at_end",
                "sub_intervals", "summary", "findings", "actions", "limitations",
                "comparisons", "context_series", "incident_series"}
    assert required <= set(body)
    assert body["event_id"] == ev.event_id


@pytest.mark.anyio
async def test_read_api_validation_and_not_found(make_client):
    client, _ = await make_client()
    r = await client.get("/maintenance/events",
                         params={"start": "2026-12-02T00:00:00"})
    assert r.status_code == 422
    r = await client.get("/maintenance/events/nope")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "event_not_found"
    r = await client.get("/maintenance/batches/nope")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "batch_not_found"


@pytest.mark.anyio
async def test_event_detail_has_comparison_series_and_incident_flags(make_client):
    from app.maintenance.events import _shift_window

    ts = MemoryTimeSeries()
    dev = "AS01-DET-01"
    for start, end in [(T, T + timedelta(minutes=2)),
                       _shift_window(T, T + timedelta(minutes=2), 1),
                       _shift_window(T, T + timedelta(minutes=2), 12)]:
        t = start
        while t <= end:
            ts.data.setdefault(("AS01", dev, "dose_rate"), {})[
                int(t.timestamp() * 1000)] = 0.1
            t += timedelta(seconds=60)
    client, _ = await make_client(timeseries=ts)
    cache = client.resources.maintenance_cache
    ev = CachedEvent(batch_id="cmp", event_id=event_id("AS01", dev, "detector.status", T),
                     site_id="AS01", equipment_id=dev, risk_type="detector",
                     health_level="watch", start_time=T, end_time=T + timedelta(minutes=2),
                     result={"status": "H1报警", "sub_intervals": []},
                     comparisons=None, updated_at=datetime.now(UTC))
    batch = BatchRecord(batch_id="cmp", window_start=START, window_end=END,
                        status="ready", created_at=datetime.now(UTC),
                        completed_at=datetime.now(UTC))
    await cache.create_batch(batch)
    await cache.replace_events("cmp", [ev])
    body = (await client.get(f"/maintenance/events/{ev.event_id}")).json()
    assert len(body["context_series"]) == 288
    assert any(p["in_incident"] for p in body["context_series"])
    for name in ("last_month", "last_year"):
        assert len(body["comparison_series"][name]["context"]) == 288
        assert body["comparison_series"][name]["incident"]
        assert body["comparison_windows"][name]["incident_start"]


@pytest.mark.anyio
async def test_multiple_detectors_are_independent():
    from app.stations.model import StationDevice

    st = _station("AS01")
    st2 = st.model_copy(update={"devices": [
        *st.devices, StationDevice(device_id="AS01-DET-02", name="second detector")]})
    ts = MemoryTimeSeries()
    for dev, start, code in (("AS01-DET-01", T, H1),
                             ("AS01-DET-02", T + timedelta(hours=1), H2)):
        t = start
        while t <= start + timedelta(minutes=2):
            ts.data.setdefault(("AS01", dev, "status"), {})[
                int(t.timestamp() * 1000)] = float(code)
            ts.data.setdefault(("AS01", dev, "dose_rate"), {})[
                int(t.timestamp() * 1000)] = 0.1
            t += timedelta(seconds=60)
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([st2]), ts, cache, catalog)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    assert len(batch.events) == 2
    assert {e.equipment_id for e in batch.events} == {"AS01-DET-01", "AS01-DET-02"}
    assert batch.events[0].event_id != batch.events[1].event_id


@pytest.mark.anyio
async def test_batch_event_gets_template_explanation_by_default():
    batch, _ = await _run(_status_store("AS01", [(T, T + timedelta(minutes=2), H1)]))
    ev = _events(batch)[0]
    assert ev["explanation"] and ev["explanation_source"] == "template"


class _FakeNarrator:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def narrate(self, evidence, candidates, system=None):
        if self.fail:
            from app.maintenance.narrator import InvalidNarration
            raise InvalidNarration("模型不可用")
        return "模型解释：设备报警，建议优先核查。", candidates[0], None


@pytest.mark.anyio
async def test_batch_event_uses_narrator_explanation():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog,
                           narrator=_FakeNarrator())
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    ev = _events(batch)[0]
    assert ev["explanation"] == "模型解释：设备报警，建议优先核查。"
    assert ev["explanation_source"] == "model"


@pytest.mark.anyio
async def test_batch_event_falls_back_to_template_if_narrator_fails():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog,
                           narrator=_FakeNarrator(fail=True))
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    ev = _events(batch)[0]
    assert ev["explanation"] and ev["explanation_source"] == "template"


@pytest.mark.anyio
async def test_every_batch_event_gets_an_explanation():
    second = T + timedelta(minutes=30)
    spans = [(T, T + timedelta(minutes=1), H1),
             (second, second + timedelta(minutes=1), H2)]
    batch, _ = await _run(_status_store("AS01", spans))
    assert len(batch.events) == 2
    assert all(e.result.get("explanation") for e in batch.events)
    assert all(e.result.get("explanation_source") == "template" for e in batch.events)


@pytest.mark.anyio
async def test_llm_disabled_does_not_call_narrator():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=2), H1)])
    s = _settings(maintenance_use_llm=False)
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    narrator = _FakeNarrator()
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog,
                           narrator=narrator)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    ev = _events(batch)[0]
    assert ev["explanation_source"] == "template"
    assert not hasattr(narrator, "calls")


class _CaptureNarrator:
    def __init__(self) -> None:
        self.evidence = None

    async def narrate(self, evidence, candidates, system=None):
        self.evidence = evidence
        self.system = system
        return "模型解释：电压异常，建议核查。", candidates[0], None


class _BatteryJudge:
    async def judge(self, evidence, candidates):
        return {"anomaly": True, "severity": "inspect",
                "reason": "电压趋势异常", "primary_action": candidates[0]}


@pytest.mark.anyio
async def test_backup_explanation_receives_battery_judgement():
    ts = _backup_store("AS02", [(T, T + timedelta(minutes=10))])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    narrator = _CaptureNarrator()
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS02")]), ts, cache, catalog,
                           battery_analyst=_BatteryJudge(), narrator=narrator)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    ev = _events(batch)[0]
    assert ev["explanation_source"] == "model"
    assert narrator.evidence["battery_judgement"]["anomaly"] is True
    assert any(f["code"] == "backup.voltage_trend" for f in ev["findings"])


@pytest.mark.anyio
async def test_offline_does_not_merge_into_a_following_h1_event():
    spans = [(T, T + timedelta(minutes=1), 4),
             (T + timedelta(minutes=2), T + timedelta(minutes=5), H1)]
    batch, _ = await _run(_status_store("AS01", spans))
    events = _events(batch)
    assert len(events) == 2
    offline = next(e for e in events if e["status"] == "设备离线")
    h1 = next(e for e in events if e["status"] == "H1报警")
    assert offline["event_code"] == "detector.offline"
    assert h1["event_code"] == "detector.status"
    assert offline["end"] < h1["start"]


@pytest.mark.anyio
async def test_single_sample_offline_is_ignored():
    batch, _ = await _run(_status_store("AS01", [(T, T, 4)]))
    assert _events(batch) == []


@pytest.mark.anyio
async def test_single_sample_comm_is_ignored():
    batch, _ = await _run(_comm_store("AS01", (T, T)))
    assert _events(batch) == []


@pytest.mark.anyio
@pytest.mark.parametrize("seed", range(20))
async def test_random_status_scenarios_do_not_crash_or_duplicate_ids(seed):
    import random

    rng = random.Random(seed)
    ts = MemoryTimeSeries()
    dev = "AS01-DET-01"
    t = START
    code = 0
    while t < END:
        if rng.random() < 0.15:
            code = rng.choice([0, 0, 0, H1, H2, FAULT, 4])
        if rng.random() > 0.03:  # occasional data gap
            ts.data.setdefault(("AS01", dev, "status"), {})[
                int(t.timestamp() * 1000)] = float(code)
            ts.data.setdefault(("AS01", dev, "dose_rate"), {})[
                int(t.timestamp() * 1000)] = 0.1
        t += timedelta(seconds=60)
    batch, _ = await _run(ts)
    assert batch.status in ("ready", "partial")
    ids = [e.event_id for e in batch.events]
    assert len(ids) == len(set(ids))
    assert all(len(i) <= 64 for i in ids)
    assert all(e.result.get("explanation") for e in batch.events)


@pytest.mark.anyio
async def test_offline_event_uses_offline_narration_rules():
    ts = _status_store("AS01", [(T, T + timedelta(minutes=5), 4)])
    s = _settings()
    catalog = ActionCatalog.load(Path(s.maintenance_action_catalog_path))
    narrator = _CaptureNarrator()
    cache = MemoryMaintenanceCache()
    service = BatchService(s, StationStore([_station("AS01")]), ts, cache, catalog,
                           narrator=narrator)
    batch = await service.run_window(START, END, data_cutoff=END, mqtt_watermark="1",
                                     versions={"test": 1})
    assert batch.events
    assert narrator.system and "设备离线" in narrator.system
    assert "duration_minutes" in narrator.evidence
    assert narrator.evidence["duration_seconds"] > 0
