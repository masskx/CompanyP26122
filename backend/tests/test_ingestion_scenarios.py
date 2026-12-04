"""L1 scenarios: real ghmes payload -> parser -> pipeline -> memory IoTDB.

Covers the status text/code precedence, communication faults, units, bad values, out-of-order
data and the 3-second repeated snapshot that the real MQTT feed sends.
"""

import json

import pytest

from app.config import BASE_DIR
from app.ingestion.ghmes import GhmesFormat
from app.ingestion.parsers import RawMessage
from app.ingestion.pipeline import Pipeline
from app.timeseries.iotdb import MemoryTimeSeries

MQTT = BASE_DIR / "data" / "mqtt"
STATIONS = BASE_DIR / "data" / "stations.json"
SITE = "AS01"
CODE = "sig-001"


def fmt() -> GhmesFormat:
    return GhmesFormat.from_file(MQTT / "ghmes.json", stations_file=STATIONS)


def channel(field, value, unit="", comm="通讯正常", status=""):
    return {"fieldName": field, "value": value, "unit": unit, "commStatus": comm,
            "status": status}


def signal(channels=(), code=CODE, name="AS01-三废区", time="2026-12-02 11:00:00"):
    return {"signalCode": code, "signalName": name, "bizSystem": "固定子站",
            "dataTime": time, "channels": list(channels)}


def payload(*signals) -> RawMessage:
    return RawMessage("ghmes/signal", json.dumps(list(signals), ensure_ascii=False).encode())


def by_key(out):
    return {(m.site, m.device_id, m.metric): m.value for m in out}


@pytest.mark.parametrize(("text", "expected"), [
    ("正常", 0), ("H1报警", 1), ("H2报警", 2), ("H1", 1), ("H2", 2),
    ("二级报警", 2), ("故障", 3), ("离线", 4),
])
def test_status_text_variants(text: str, expected: int):
    f = fmt()
    out = by_key(f.parse(payload(signal(channels=[
        channel("gamma_status", 0, status=text)]))))
    assert out[(SITE, "AS01-DET-01", "status")] == expected
    assert not f.partial_rejections


def test_unknown_status_text_is_counted_not_guessed():
    f = fmt()
    out = by_key(f.parse(payload(signal(channels=[
        channel("gamma_status", 7, status="未知报警")]))))
    assert (SITE, "AS01-DET-01", "status") not in out
    assert f.partial_rejections["unknown_code"] == 1


def test_comm_fault_forces_detector_offline():
    f = fmt()
    out = by_key(f.parse(payload(signal(channels=[
        channel("gamma_status", 0, status="正常", comm="通讯故障"),
        channel("gamma_instant", 0.1, "μGy/h", comm="通讯故障")]))))
    assert out[(SITE, "AS01-DET-01", "comm")] == 0.0
    assert out[(SITE, "AS01-DET-01", "status")] == 4.0


@pytest.mark.parametrize(("text", "raw", "ac"), [("市电", 0, 1), ("电池", 1, 0),
                                                 ("市电报警", 0, 0)])
def test_power_status_text_maps_to_ac_power(text: str, raw: int, ac: int):
    f = fmt()
    out = by_key(f.parse(payload(signal(channels=[
        channel("power_status", raw, status=text)]))))
    assert out[(SITE, "AS01-BAT-01", "power_status")] == raw
    assert out[(SITE, "AS01-BAT-01", "ac_power")] == ac


def test_units_and_missing_values():
    f = fmt()
    out = by_key(f.parse(payload(signal(channels=[
        channel("gamma_instant", 100, "nGy/h"),
        channel("gamma_avg", 0.0001, "mGy/h"),
        channel("gamma_std", None),
        channel("gamma_status", 0, status="正常")]))))
    assert out[(SITE, "AS01-DET-01", "dose_rate")] == pytest.approx(0.1)
    assert out[(SITE, "AS01-DET-01", "dose_rate_avg")] == pytest.approx(0.1)
    assert (SITE, "AS01-DET-01", "dose_rate_std") not in out
    assert f.partial_rejections["missing_value"] == 1


@pytest.mark.anyio
async def test_three_second_identical_snapshot_is_skipped():
    payloads = payload(signal(channels=[channel("gamma_instant", 0.1, "μGy/h"),
                                       channel("gamma_status", 0, status="正常")]))
    messages = [payloads] * 20

    class Source:
        async def run(self, emit):
            for m in messages:
                await emit(m)

    ts = MemoryTimeSeries()
    pipe = Pipeline(Source(), fmt(), ts, sample_interval_seconds=60,
                    deduplicate_messages=True, flush_seconds=0.01)
    await pipe.run()
    assert pipe.stats.duplicates == 19
    assert pipe.stats.written == 3  # status + dose_rate + comm
    assert len(ts.data[(SITE, "AS01-DET-01", "dose_rate")]) == 1


@pytest.mark.anyio
async def test_data_time_moving_inside_one_minute_writes_one_bucket():
    messages = [payload(signal(time=f"2026-12-02 11:00:{i * 3:02d}",
                               channels=[channel("gamma_instant", 0.1, "μGy/h"),
                                         channel("gamma_status", 0, status="正常")]))
                for i in range(20)]
    messages += [payload(signal(time=f"2026-12-02 11:01:{i * 3:02d}",
                                channels=[channel("gamma_instant", 0.2, "μGy/h"),
                                          channel("gamma_status", 0, status="正常")]))
                 for i in range(20)]

    class Source:
        async def run(self, emit):
            for m in messages:
                await emit(m)

    ts = MemoryTimeSeries()
    pipe = Pipeline(Source(), fmt(), ts, sample_interval_seconds=60,
                    deduplicate_messages=True, flush_seconds=0.01)
    await pipe.run()
    assert pipe.stats.written == 6  # status + dose_rate + comm, 2 minute buckets
    assert pipe.stats.downsampled == 114
    assert len(ts.data[(SITE, "AS01-DET-01", "dose_rate")]) == 2


@pytest.mark.anyio
async def test_out_of_order_older_sample_does_not_replace_newer():
    newer = payload(signal(time="2026-12-02 11:00:00",
                           channels=[channel("gamma_instant", 0.2, "μGy/h")]))
    older = payload(signal(time="2026-12-02 10:59:57",
                           channels=[channel("gamma_instant", 0.1, "μGy/h")]))

    class Source:
        async def run(self, emit):
            await emit(newer)
            await emit(older)

    ts = MemoryTimeSeries()
    pipe = Pipeline(Source(), fmt(), ts, sample_interval_seconds=60,
                    deduplicate_messages=True, flush_seconds=0.01)
    await pipe.run()
    assert len(ts.data[(SITE, "AS01-DET-01", "dose_rate")]) == 1
    assert next(iter(ts.data[(SITE, "AS01-DET-01", "dose_rate")].values())) == 0.2
    assert pipe.stats.downsampled == 2  # dose_rate + comm skipped as an older bucket


@pytest.mark.anyio
async def test_malformed_payload_is_rejected_without_crashing():
    class Source:
        async def run(self, emit):
            await emit(RawMessage("ghmes/signal", b"{not-json"))

    ts = MemoryTimeSeries()
    pipe = Pipeline(Source(), fmt(), ts, sample_interval_seconds=60, flush_seconds=0.01)
    await pipe.run()
    assert pipe.stats.written == 0
    assert pipe.stats.rejected["bad_payload"] == 1
