"""Real IoTDB / MQTT. Skipped unless IOTDB_TEST_HOST / MQTT_TEST_HOST are set."""

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.config import Settings
from app.ingestion.parsers import TelemetryV1Format
from app.ingestion.pipeline import MqttPublisher, MqttSource, Pipeline
from app.ingestion.simulator import SimulatedSource
from app.stations.model import Station
from app.timeseries.iotdb import WATERMARK_SERIES, IoTDB, Measurement, MemoryTimeSeries

pytestmark = pytest.mark.anyio


@pytest.fixture
async def iotdb():
    if not os.environ.get("IOTDB_TEST_HOST"):
        pytest.skip("IOTDB_TEST_HOST not set")
    s = Settings(_env_file=None, iotdb_host=os.environ["IOTDB_TEST_HOST"],
                 iotdb_root=f"root.it_{uuid.uuid4().hex[:8]}")
    db = IoTDB(s)
    yield db
    await db._run(lambda session: session.execute_non_query_statement(
        f"DELETE DATABASE {s.iotdb_root}"))
    await db.close()


async def test_iotdb_schema_write_query_aggregate(iotdb):
    t0 = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=30)
    assert (await iotdb.ensure_schema([("AS01", "AS01-DET-01", "dose_rate")]))["created"] == 1
    assert (await iotdb.ensure_schema([("AS01", "AS01-DET-01", "dose_rate")]))["existing"] == 1
    await iotdb.write([Measurement("AS01", "AS01-DET-01", "dose_rate",
                                   t0 + timedelta(minutes=i), float(i)) for i in range(30)])
    points = await iotdb.query("AS01", "AS01-DET-01", "dose_rate", t0, t0 + timedelta(hours=1))
    assert [p.value for p in points] == [float(i) for i in range(30)]
    buckets = await iotdb.aggregate("AS01", "AS01-DET-01", "dose_rate", t0,
                                    t0 + timedelta(minutes=30), 600)
    assert [(b.avg, b.min, b.max, b.count) for b in buckets] == \
        [(4.5, 0.0, 9.0, 10), (14.5, 10.0, 19.0, 10), (24.5, 20.0, 29.0, 10)]
    latest = await iotdb.latest("AS01", "AS01-DET-01", "dose_rate")
    assert latest.value == 29.0
    assert await iotdb.query("AS01", "NOPE", "dose_rate", t0, t0 + timedelta(hours=1)) == []
    assert await iotdb.latest("AS01", "NOPE", "dose_rate") is None
    assert await iotdb.delete([("AS01", "AS01-DET-01", "dose_rate")]) == 1
    await iotdb.ensure_schema([WATERMARK_SERIES])
    await iotdb.write([Measurement(*WATERMARK_SERIES[:2], WATERMARK_SERIES[2], t0, 18427.0)])
    assert (await iotdb.latest(*WATERMARK_SERIES)).value == 18427.0
    await iotdb.purge()
    assert await iotdb.latest(*WATERMARK_SERIES) is None


async def test_mqtt_round_trip():
    if not os.environ.get("MQTT_TEST_HOST"):
        pytest.skip("MQTT_TEST_HOST not set")
    prefix = f"it/{uuid.uuid4().hex[:8]}"
    s = Settings(_env_file=None, mqtt_host=os.environ["MQTT_TEST_HOST"],
                 mqtt_topics=[f"{prefix}/#"], ingest_topic_prefix=prefix)
    store = MemoryTimeSeries()
    pipe = Pipeline(MqttSource(s), TelemetryV1Format(prefix), store, flush_seconds=0.1)
    task = asyncio.create_task(pipe.run())
    await asyncio.sleep(0.5)
    station = Station.model_validate({"station_id": "S", "name": "s", "sampling_interval_s": 60,
                                      "devices": [{"device_id": "S-DET-01", "name": "d"}]})
    now = datetime.now(UTC)
    sent = await MqttPublisher(s).run(SimulatedSource([station], backfill_hours=0.5,
                                                      realtime=False, topic_prefix=prefix,
                                                      clock=lambda: now))
    for _ in range(50):
        if pipe.stats.written >= 30 * 20 and pipe.watermark == 90:
            break
        await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    # 30 instants x 3 units: detector 5 values, battery 5, environment 10 (no rain gauge)
    assert sent == 90 and pipe.stats.written == 30 * 20 and not pipe.stats.rejected
    assert pipe.watermark == 90


async def test_mqtt_round_trip_ghmes():
    """The simulator publishes ghmes/signal snapshots over the broker; the ingester reads them
    back with the ghmes profile and advances the time watermark."""
    if not os.environ.get("MQTT_TEST_HOST"):
        pytest.skip("MQTT_TEST_HOST not set")
    from app.ingestion.ghmes import GhmesFormat, GhmesProfile

    topic = f"it/{uuid.uuid4().hex[:8]}/ghmes/signal"
    s = Settings(_env_file=None, mqtt_host=os.environ["MQTT_TEST_HOST"], mqtt_topics=[topic])
    base = GhmesFormat.from_settings(s).profile
    profile = GhmesProfile.model_validate({**base.model_dump(), "topic": topic})
    store = MemoryTimeSeries()
    pipe = Pipeline(MqttSource(s), GhmesFormat(profile), store, flush_seconds=0.1)
    task = asyncio.create_task(pipe.run())
    await asyncio.sleep(0.5)
    station = Station.model_validate({"station_id": "ST01", "name": "s", "sampling_interval_s": 60,
                                      "devices": [{"device_id": "ST01-DET-01", "name": "d"}]})
    now = datetime.now(UTC)
    src = SimulatedSource([station], backfill_hours=0.5, realtime=False, clock=lambda: now,
                          fmt=GhmesFormat(profile))
    sent = await MqttPublisher(s).run(src)
    for _ in range(50):
        last = max(store.data.get(("ST01", "ST01-DET-01", "dose_rate"), {0: 0}))
        if pipe.stats.received >= 30 and pipe.watermark == last:
            break
        await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    # one snapshot per instant with every mapped field (no `feed` given): detector 5,
    # battery 3 (voltage, raw power code, ac_power), environment 10 (no rain gauge)
    assert sent == 30 and pipe.stats.written == 30 * 18 and not pipe.stats.rejected
    points = store.data[("ST01", "ST01-DET-01", "dose_rate")]  # after the final flush
    assert pipe.watermark == max(points) and len(points) == 30
