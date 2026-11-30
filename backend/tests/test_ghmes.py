"""ghmes/signal snapshots (the format sent by the MQTT administrator) -> IoTDB measurements."""

import json
from datetime import UTC, datetime

import pytest

from app.config import BASE_DIR
from app.ingestion.ghmes import GhmesFormat, GhmesProfile
from app.ingestion.parsers import RawMessage, Rejected, TelemetryV1Format
from app.ingestion.pipeline import FileSource, Pipeline
from app.ingestion.simulator import SimulatedSource
from app.maintenance.schemas import AnalysisRequest, watermark_value
from app.stations.model import STATUS_CODES, DeviceStatus
from app.stations.store import known_equipment, load_directory
from app.timeseries.iotdb import MemoryTimeSeries

pytestmark = pytest.mark.anyio
MQTT = BASE_DIR / "data" / "mqtt"
STATIONS = BASE_DIR / "data" / "stations.json"
EXAMPLE = MQTT / "ghmes.example.jsonl"
OFFLINE = float(STATUS_CODES[DeviceStatus.OFFLINE])


def fmt() -> GhmesFormat:
    """Profile + station directory (signals identified by their signal_code)."""
    return GhmesFormat.from_file(MQTT / "ghmes.json", stations_file=STATIONS)


def captured(line: int) -> RawMessage:
    rows = [json.loads(x) for x in EXAMPLE.read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")]
    return RawMessage(rows[line]["topic"],
                      json.dumps(rows[line]["payload"], ensure_ascii=False).encode())


def by_key(out) -> dict:
    return {(m.site, m.device_id, m.metric): m.value for m in out}


def test_real_sample_all_comm_faults(stations):
    """The main server's sample: 24 signals, every channel 通讯故障 with placeholder zeros.
    No zero is stored as a reading; every object is recognised."""
    f = fmt()
    out = f.parse(captured(0))
    got = by_key(out)
    assert not f.partial_rejections
    assert {m for _, _, m in got} == {"station_status", "status", "comm"}
    assert all(v == 0.0 for (_, _, m), v in got.items() if m == "comm")
    assert all(v == OFFLINE for (_, _, m), v in got.items() if m != "comm")
    assert {s for s, _, _ in got} == {s.station_id for s in stations} | \
        {"M01", "MET01", "WS01", "WS02", "WS03", "WS04", "WS05"}
    # 总状态 only exists on the six full stations
    assert sorted(s for s, _, m in got if m == "station_status") == \
        ["AS01", "AS02", "AS03", "BS01", "BS02", "BS03"]
    # the three 华能新增子站 have no code in their name: identified by signal_code
    assert got[("HN02", "HN02-DET-01", "status")] == OFFLINE
    # dataTime has no zone: read in Asia/Shanghai; the watermark is that time in epoch ms
    assert out[0].time == datetime(2026, 11, 30, 7, 44, 47, tzinfo=UTC)
    assert f.last_sequence == int(out[0].time.timestamp() * 1000)


def test_server_heartbeat():
    f = fmt()
    out = f.parse(captured(1))
    assert [(m.site, m.device_id, m.metric, m.value) for m in out] == \
        [("_sys", "ghmes", "server_running", 1.0)]
    assert out[0].time == datetime(2026, 11, 30, 7, 44, 53, tzinfo=UTC)
    assert f.last_sequence is None  # a heartbeat does not move the data watermark
    stopped = RawMessage("ghmes/server/status", json.dumps(
        {"name": "GHMES-Server", "running": False, "timestamp": "2026-11-30 15:50:00"}).encode())
    assert f.parse(stopped)[0].value == 0.0
    with pytest.raises(Rejected, match="bad_payload"):
        f.parse(RawMessage("ghmes/server/status", b'{"name": "x"}'))


def test_normal_snapshot():
    out = by_key(fmt().parse(captured(2)))
    # full station (deviceCode station1)
    det, bat, env = ("AS01", "AS01-DET-01"), ("AS01", "AS01-BAT-01"), ("AS01", "AS01-ENV-01")
    assert out[(*det, "dose_rate")] == pytest.approx(0.086)          # μGy/h as reported
    assert out[(*det, "dose_rate_std")] == pytest.approx(0.004)
    assert out[(*det, "status")] == 0.0 and out[(*det, "comm")] == 1.0  # status text 正常
    assert out[(*bat, "power_status")] == 0.0 and out[(*bat, "ac_power")] == 1.0  # code 0 = mains
    assert out[(*bat, "battery_voltage")] == 13.2
    assert out[(*env, "station_status")] == 0.0 and out[(*env, "carbon_sampler")] == 0.0
    assert out[(*env, "door")] == 0.0 and out[(*env, "shelter_temp")] == 22.5
    # 高温堆 station: gwd's gamma_avg is its dose rate, weather from 华能DCS, no battery
    gdet, genv = ("AS11", "AS11-DET-01"), ("AS11", "AS11-ENV-01")
    assert out[(*gdet, "dose_rate")] == out[(*gdet, "dose_rate_avg")] == pytest.approx(0.085)
    assert out[(*genv, "link_status")] == 0.0 and out[(*genv, "rainfall")] == 0.0
    assert out[(*genv, "wind_speed")] == 2.6 and out[(*genv, "wind_direction")] == 135
    assert not any(s == "AS11" and e.endswith("BAT-01") for s, e, _ in out)
    assert out[("HN01", "HN01-DET-01", "dose_rate")] == pytest.approx(0.085)
    # auxiliary sources, as reported
    assert out[("M01", "M01-VEH-01", "gamma_dose_rate")] == pytest.approx(0.11)  # μSv/h as is
    assert out[("M01", "M01-VEH-01", "lat_wgs84")] == pytest.approx(37.1)
    assert out[("MET01", "MET01-TWR-01", "wind_speed_10")] > 0
    assert out[("WS03", "WS03-01", "power_status")] == 0.0
    assert out[("WS03", "WS03-01", "fault_status")] == 0.0
    # everything maps onto equipment of the station directory
    known = known_equipment(STATIONS)
    assert {(s, e) for s, e, _ in out} <= known


def test_status_text_before_code():
    """The channel's status text (e.g. 二级报警) is used before the numeric code."""
    f = fmt()
    alarm = {"deviceCode": "gwd", "fieldName": "gamma_status", "value": 0, "status": "二级报警",
             "commStatus": "通讯正常"}
    out = by_key(f.parse(message(signal("AS11-高温堆双围墙东北角", [alarm], code="sig-007"))))
    assert out[("AS11", "AS11-DET-01", "status")] == 2.0


def channel(field, value, unit="", comm="通讯正常"):
    return {"fieldName": field, "value": value, "unit": unit, "commStatus": comm}


def signal(name="AS02-综合楼", channels=(), code="sig-002", biz="固定子站",
           time="2026-11-23 20:16:16"):
    return {"signalCode": code, "signalName": name, "bizSystem": biz, "dataTime": time,
            "channels": list(channels)}


def message(*signals, topic="ghmes/signal") -> RawMessage:
    return RawMessage(topic, json.dumps(list(signals), ensure_ascii=False).encode())


def test_partial_problems_are_counted_not_fatal():
    f = fmt()
    out = f.parse(message(
        signal(channels=[channel("gamma_instant", 86, "nGy/h"), channel("gamma_status", 7),
                         channel("mystery", 1), channel("gamma_avg", None),
                         channel("gamma_std", 1, "μSv/h"),
                         channel("total_status", 1, comm="通讯不稳")]),
        signal("潮汐站", code="sig-099"),                      # no station id in the name
        signal("X", biz="废液采样", code="sig-050")))           # unknown object
    got = by_key(out)
    assert got[("AS02", "AS02-DET-01", "dose_rate")] == pytest.approx(0.086)  # nGy/h -> μGy/h
    assert got[("AS02", "AS02-ENV-01", "station_status")] == 1.0  # unknown comm text: kept
    assert ("AS02", "AS02-DET-01", "status") not in got and \
        ("AS02", "AS02-DET-01", "dose_rate_std") not in got
    assert f.partial_rejections == {"unknown_code": 1, "unmapped_field:mystery": 1,
                                    "missing_value": 1,
                                    "unknown_unit": 1, "unknown_comm_status": 1,
                                    "unmapped_signal": 2}
    with pytest.raises(Rejected, match="bad_topic"):
        f.parse(message(signal(), topic="other/topic"))
    with pytest.raises(Rejected, match="bad_timestamp"):
        f.parse(message(signal(channels=[channel("gamma_instant", 1)], time="yesterday")))


def test_profile_overrides():
    profile = GhmesProfile.model_validate({
        **json.loads((MQTT / "ghmes.json").read_text(encoding="utf-8")),
        "station_map": {"sig-777": "BS11"}, "ignore_fields": ["mystery"]})
    f = GhmesFormat(profile)
    out = by_key(f.parse(message(signal("whatever", code="sig-777", time="2026-11-23T12:00:00Z",
                                        channels=[channel("gamma_instant", 0.1),
                                                  channel("mystery", 2)]))))
    assert out == {("BS11", "BS11-DET-01", "dose_rate"): 0.1, ("BS11", "BS11-DET-01", "comm"): 1}
    assert not f.partial_rejections
    with pytest.raises(ValueError, match="belongs to"):
        GhmesProfile.model_validate({"channels": {"x": [{"unit": "detector",
                                                         "metric": "battery_voltage"}]}})


async def test_pipeline_replays_capture_and_tracks_time_watermark():
    ts = MemoryTimeSeries()
    pipe = Pipeline(FileSource(EXAMPLE), fmt(), ts,
                    known_devices=known_equipment(BASE_DIR / "data" / "stations.json"))
    await pipe.run()
    assert pipe.stats.rejected == {} and pipe.stats.written > 40
    second = datetime(2026, 11, 30, 7, 45, 47, tzinfo=UTC)
    assert pipe.watermark == int(second.timestamp() * 1000)
    # replaying older data later never moves the stored watermark backwards
    later = int(second.timestamp() * 1000) + 3_600_000
    replay = Pipeline(FileSource(EXAMPLE), fmt(), ts, watermark=later)
    await replay.run()
    assert replay.watermark == later and replay.stats.written == pipe.stats.written
    assert (await ts.latest("_sys", "ingest", "watermark")).value == pipe.watermark


async def test_simulator_round_trip_matches_telemetry_v1(stations):
    """The simulator publishes ghmes snapshots with exactly the fields each station's feed
    has; read back, they give the same readings as the telemetry_v1 path for those fields."""
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    picked = [s for s in stations if s.station_id in ("AS02", "AS03", "BS03", "AS11", "AS12")]

    async def run(make) -> MemoryTimeSeries:
        ts = MemoryTimeSeries()
        src = SimulatedSource(picked, backfill_hours=3, realtime=False, seed=1,
                              clock=lambda: now, fmt=make())
        await Pipeline(src, make(), ts, batch_size=50_000).run()
        return ts

    ghmes, v1 = await run(fmt), await run(TelemetryV1Format)
    for metric in ("dose_rate", "battery_voltage", "ac_power", "rainfall", "status",
                   "station_status", "door", "shelter_temp", "wind_speed"):
        keys = [k for k in ghmes.data if k[2] == metric]
        assert keys, metric
        for k in keys:
            assert ghmes.data[k] == pytest.approx(v1.data[k]), k
    # what the real feed does not carry is not sent
    assert not [k for k in ghmes.data if k[2] in ("charging", "runtime_hours")]
    assert not [k for k in ghmes.data if k[0] == "AS11" and k[1].endswith("BAT-01")]


def test_watermark_accepts_epoch_ms_or_iso_time():
    assert watermark_value("18427") == 18427
    assert watermark_value("2026-11-23T20:16:16+08:00") == 1795436176000
    base = {"analysis_id": "a", "site_id": "AS01", "analysis_type": "detector",
            "observation_window": {"start": "2026-11-23T00:00:00+08:00",
                                   "end": "2026-11-24T00:00:00+08:00"}}
    assert AnalysisRequest.model_validate({**base, "mqtt_watermark": "2026-11-23T20:16:16Z"})
    for bad in ("abc", "2026-11-23T20:16:16"):  # no time zone
        with pytest.raises(ValueError):
            AnalysisRequest.model_validate({**base, "mqtt_watermark": bad})


async def test_auxiliary_endpoints(make_client):
    ts = MemoryTimeSeries()
    await Pipeline(FileSource(EXAMPLE), fmt(), ts).run()
    client, _ = await make_client(None, timeseries=ts)
    sources = (await client.get("/auxiliary")).json()
    assert [a["source_id"] for a in sources] == ["M01", "MET01", "WS01", "WS02", "WS03",
                                                 "WS04", "WS05"]
    m01 = (await client.get("/auxiliary/M01")).json()
    assert m01["latest"]["comm"]["value"] == "ok"
    dose = m01["latest"]["channels"]["gamma_dose_rate"]
    assert dose["value"] == pytest.approx(0.11) and dose["unit"] == "μSv/h"
    t = (await client.get("/auxiliary/MET01/telemetry", params={
        "field": "rainfall", "start": "2026-11-30T00:00:00+08:00",
        "end": "2026-12-01T00:00:00+08:00"})).json()
    assert t["label"] == "降雨量" and len(t["points"]) == 1
    assert (await client.get("/auxiliary/NOPE")).status_code == 404
    assert (await client.get("/auxiliary/M01/telemetry",
                             params={"field": "nope"})).status_code == 404
    st = (await client.get("/stations/AS01")).json()["latest"]
    assert st["environment"]["station_status"]["value"] == "normal"
    assert st["backup_power"]["power_status"] == {"time": st["backup_power"]["power_status"]
                                                  ["time"], "value": 0, "code": True}
    h = (await client.get("/health")).json()["checks"]
    assert h["stations"]["auxiliary_sources"] == 7 and h["mqtt_watermark"]["parser"] == "ghmes"
    assert h["mqtt_source"] == {"status": "ok", "heartbeat": {
        "running": True, "time": "2026-11-30T07:44:53+00:00"}}


def test_new_fields_in_the_same_structure():
    """The feed will grow (e.g. battery voltage) but keep its structure: a field already in the
    profile is stored at once; an unknown one is counted by name until it is added."""
    f = fmt()
    out = by_key(f.parse(message(signal("AS01-三废区", code="sig-001", channels=[
        channel("gamma_instant", 0.09, "μGy/h"), channel("battery_voltage", 12.6, "V"),
        channel("battery_temp", 21.0, "℃")]))))
    assert out[("AS01", "AS01-BAT-01", "battery_voltage")] == 12.6
    assert f.partial_rejections == {"unmapped_field:battery_temp": 1}


async def test_one_message_lists_every_station_tower_and_vehicle(stations):
    """As in the real feed: one ghmes/signal message per instant with every station (a dozen
    later) plus the weather tower and the monitoring vehicle."""
    _, auxiliary = load_directory(BASE_DIR / "data" / "stations.json")
    picked = [s for s in stations if s.sampling_interval_s == 60][:12]
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    sent: list[RawMessage] = []

    async def collect(m: RawMessage) -> None:
        sent.append(m)

    await SimulatedSource(picked, backfill_hours=0.25, realtime=False, clock=lambda: now,
                          fmt=fmt(), auxiliary=auxiliary).run(collect)
    assert len(sent) == 16  # one message per minute, both ends of the 15 min included
    body = json.loads(sent[-1].payload)
    assert [s["bizSystem"] for s in body].count("固定子站") == 12
    assert {s["signalName"] for s in body} >= {"环境监测车", "100 米气象塔"}
    assert len({s["dataTime"] for s in body}) == 1

    ts = MemoryTimeSeries()
    known = known_equipment(STATIONS)

    class Replay:
        async def run(self, emit):
            for m in sent:
                await emit(m)

    pipe = Pipeline(Replay(), fmt(), ts, known_devices=known)
    await pipe.run()
    assert not pipe.stats.rejected
    assert pipe.watermark == int(now.timestamp() * 1000)  # the newest dataTime
    tower = {k[2] for k in ts.data if k[0] == "MET01"}
    assert {"wind_speed_100", "temp_10", "rainfall", "comm"} <= tower
    lat = ts.data[("M01", "M01-VEH-01", "lat_wgs84")]
    assert len(lat) == 16 and all(37 < v < 37.2 for v in lat.values())
    assert {k[0] for k in ts.data} >= {s.station_id for s in picked}
