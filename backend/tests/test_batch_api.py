"""Batch trigger/read API without MQTT: idempotency, force and validation."""

from datetime import timedelta

import pytest


@pytest.mark.anyio
async def test_batch_trigger_idempotency_force_and_read(make_client, store):
    client, _ = await make_client(timeseries=store)
    end = store.now
    start = end - timedelta(days=1)
    url = "http://t/internal/v1/maintenance/batches"
    body = {"window_start": start.isoformat(), "window_end": end.isoformat(),
            "site_id": "AS01", "force": False}
    first = await client.post(url, json=body)
    assert first.status_code == 200, first.text
    batch = first.json()
    assert batch["status"] in ("ready", "partial")
    assert batch["events"]
    assert all(e["result"]["explanation"] for e in batch["events"])
    assert all(e["result"]["explanation_source"] in ("model", "template")
               for e in batch["events"])

    second = await client.post(url, json=body)
    assert second.status_code == 200
    assert second.json()["batch_id"] == batch["batch_id"]

    forced = await client.post(url, json={**body, "force": True})
    assert forced.status_code == 200
    assert forced.json()["batch_id"] == batch["batch_id"]

    latest = (await client.get("/maintenance/batches/latest")).json()
    assert latest["batch_id"] == batch["batch_id"]
    detail = await client.get(f"/maintenance/events/{batch['events'][0]['event_id']}")
    assert detail.status_code == 200
    assert detail.json()["explanation"]
    assert detail.json()["comparison_series"] is not None
    assert (await client.get("/maintenance/events")).status_code == 200


@pytest.mark.anyio
async def test_list_reads_work_orders_in_one_query(make_client):
    """A list response must not issue one work-order query per event (N+1)."""
    from datetime import UTC, datetime

    from app.db.maintenance_cache import BatchRecord, CachedEvent
    from app.db.work_orders import MemoryWorkOrderStore
    from app.maintenance.events import event_id

    class CountingWorkOrders(MemoryWorkOrderStore):
        def __init__(self) -> None:
            super().__init__()
            self.get_calls = 0
            self.get_many_calls = 0

        async def get(self, event_id):
            self.get_calls += 1
            return await super().get(event_id)

        async def get_many(self, event_ids):
            self.get_many_calls += 1
            return await super().get_many(event_ids)

    work_orders = CountingWorkOrders()
    client, _ = await make_client(work_orders=work_orders)
    now = datetime.now(UTC)
    batch_id = "batch-nplus1"
    events = [
        CachedEvent(batch_id=batch_id,
                    event_id=event_id("AS01", "AS01-DET-01", "detector.status",
                                      now - timedelta(minutes=10 * i)),
                    site_id="AS01", equipment_id="AS01-DET-01", risk_type="detector",
                    health_level="watch", start_time=now - timedelta(minutes=10 * i),
                    end_time=now - timedelta(minutes=10 * i - 1),
                    result={"status": "H1报警", "summary": "x", "sub_intervals": [],
                            "explanation": "x", "explanation_source": "template"},
                    comparisons=None, updated_at=now)
        for i in range(3)
    ]
    cache = client.resources.maintenance_cache
    await cache.create_batch(BatchRecord(batch_id=batch_id, window_start=now - timedelta(days=1),
                                         window_end=now, status="ready", created_at=now,
                                         completed_at=now))
    await cache.replace_events(batch_id, events)

    assert (await client.get("/maintenance/batches/latest")).status_code == 200
    assert (await client.get("/maintenance/events")).status_code == 200
    assert work_orders.get_calls == 0
    assert work_orders.get_many_calls == 2   # one for each list request

    detail = await client.get(f"/maintenance/events/{events[0].event_id}")
    assert detail.status_code == 200
    assert work_orders.get_calls == 1


@pytest.mark.anyio
async def test_batch_window_validation(make_client):
    client, _ = await make_client()
    url = "http://t/internal/v1/maintenance/batches"
    r = await client.post(url, json={"window_start": "2026-12-02T00:00:00"})
    assert r.status_code == 422
    r = await client.post(url, json={
        "window_start": "2026-12-03T00:00:00+08:00",
        "window_end": "2026-12-02T00:00:00+08:00"})
    assert r.status_code == 422


@pytest.mark.anyio
async def test_concurrent_batch_trigger_same_window(make_client, store):
    import asyncio
    client, _ = await make_client(timeseries=store)
    end = store.now
    start = end - timedelta(days=1)
    url = "http://t/internal/v1/maintenance/batches"
    body = {"window_start": start.isoformat(), "window_end": end.isoformat(),
            "site_id": "AS01"}
    first, second = await asyncio.gather(client.post(url, json=body),
                                         client.post(url, json=body))
    assert first.status_code == second.status_code == 200
    a, b = first.json(), second.json()
    assert a["batch_id"] == b["batch_id"]
    latest = (await client.get("/maintenance/batches/latest")).json()
    assert latest["batch_id"] == a["batch_id"]
    assert len(latest["events"]) == len(a["events"])


@pytest.mark.anyio
async def test_read_api_hides_confirmed_work_order_events(make_client):
    from datetime import UTC, datetime

    from app.db.maintenance_cache import BatchRecord, CachedEvent
    from app.maintenance.events import event_id

    client, _ = await make_client()
    now = datetime.now(UTC)
    eid = event_id("AS01", "AS01-DET-01", "detector.status", now)
    cache = client.resources.maintenance_cache
    event = CachedEvent(batch_id="wo-filter", event_id=eid, site_id="AS01",
                        equipment_id="AS01-DET-01", risk_type="detector",
                        health_level="watch", start_time=now, end_time=now,
                        result={"status": "H1报警", "summary": "x", "sub_intervals": [],
                                "explanation": "x", "explanation_source": "template"},
                        comparisons=None, updated_at=now)
    await cache.create_batch(BatchRecord(batch_id="wo-filter", window_start=now,
                                         window_end=now, status="ready", created_at=now,
                                         completed_at=now))
    await cache.replace_events("wo-filter", [event])
    wo = {"event_id": eid, "site_id": "AS01", "equipment_id": "AS01-DET-01",
          "risk_type": "detector", "health_level": "watch",
          "triggered_at": now.isoformat(), "updated_at": now.isoformat()}
    r = await client.put(f"http://t/internal/v1/maintenance/work-orders/{eid}", json=wo)
    assert r.status_code == 200
    r = await client.put(f"http://t/internal/v1/maintenance/work-orders/{eid}/review", json={
        "outcome": "accurate", "comment": "done", "reviewed_at": now.isoformat(),
        "updated_at": now.isoformat()})
    assert r.status_code == 200
    body = (await client.get("/maintenance/events")).json()
    assert body["total"] == 0
    body = (await client.get("/maintenance/events", params={"include_handled": "true"})).json()
    assert body["total"] == 1
    assert body["events"][0]["work_order"]["status"] == "confirmed"
    detail = await client.get(f"/maintenance/events/{eid}")
    assert detail.status_code == 200 and detail.json()["work_order"]["review_outcome"] == "accurate"


@pytest.mark.anyio
async def test_empty_optional_query_values_are_ignored(make_client):
    from datetime import UTC, datetime

    from app.db.maintenance_cache import BatchRecord, CachedEvent
    from app.maintenance.events import event_id

    client, _ = await make_client()
    now = datetime.now(UTC)
    eid = event_id("AS01", "AS01-DET-01", "detector.status", now)
    cache = client.resources.maintenance_cache
    event = CachedEvent(batch_id="empty-query", event_id=eid, site_id="AS01",
                        equipment_id="AS01-DET-01", risk_type="detector",
                        health_level="watch", start_time=now, end_time=now,
                        result={"status": "H1报警", "sub_intervals": [], "summary": "x"},
                        comparisons=None, updated_at=now)
    await cache.create_batch(BatchRecord(batch_id="empty-query", window_start=now,
                                         window_end=now, status="ready", created_at=now,
                                         completed_at=now))
    await cache.replace_events("empty-query", [event])
    r = await client.get("/maintenance/events", params={"site_id": ""})
    assert r.status_code == 200 and r.json()["total"] == 1
    r = await client.get("/maintenance/events", params={"start": "", "end": ""})
    assert r.status_code == 200 and r.json()["total"] == 1
    r = await client.get("/maintenance/batches/latest", params={"site_id": ""})
    assert r.status_code == 200 and len(r.json()["events"]) == 1
