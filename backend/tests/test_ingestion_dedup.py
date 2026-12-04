import json
from datetime import UTC, datetime, timedelta

import pytest

from app.ingestion.parsers import RawMessage
from app.ingestion.pipeline import Pipeline
from app.timeseries.iotdb import Measurement, MemoryTimeSeries


class Source:
    def __init__(self, messages: list[dict]) -> None:
        self.messages = messages

    async def run(self, emit):
        for item in self.messages:
            await emit(RawMessage("ghmes/signal", json.dumps(item).encode()))


class Parser:
    last_sequence = None
    partial_rejections = {}

    def parse(self, message: RawMessage) -> list[Measurement]:
        item = json.loads(message.payload)
        return [Measurement(item["site"], item["device"], item["metric"],
                            datetime.fromisoformat(item["time"]), item["value"])]


def _item(time: datetime, value: float) -> dict:
    return {"site": "AS01", "device": "AS01-DET-01", "metric": "dose_rate",
            "time": time.isoformat(), "value": value}


@pytest.mark.anyio
async def test_identical_snapshots_are_skipped():
    now = datetime.now(UTC) - timedelta(hours=1)
    same = _item(now, 0.1)
    ts = MemoryTimeSeries()
    pipe = Pipeline(Source([same] * 20), Parser(), ts, batch_size=100,
                    flush_seconds=0.01, sample_interval_seconds=60,
                    deduplicate_messages=True)
    await pipe.run()
    points = await ts.query("AS01", "AS01-DET-01", "dose_rate", now - timedelta(minutes=1),
                            now + timedelta(minutes=1))
    assert len(points) == 1
    assert pipe.stats.duplicates == 19
    assert pipe.stats.written == 1


@pytest.mark.anyio
async def test_sample_interval_keeps_one_point_per_bucket():
    start = (datetime.now(UTC) - timedelta(hours=1)).replace(second=0, microsecond=0)
    # 20 pushes per 60 s bucket, exactly like a repeated MQTT snapshot whose dataTime moves
    # every 3 s while the device sample is unchanged.
    messages = [_item(start + timedelta(seconds=i * 3), 0.1) for i in range(20)]
    messages += [_item(start + timedelta(seconds=60 + i * 3), 0.2) for i in range(20)]
    ts = MemoryTimeSeries()
    pipe = Pipeline(Source(messages), Parser(), ts, batch_size=100,
                    flush_seconds=0.01, sample_interval_seconds=60,
                    deduplicate_messages=True)
    await pipe.run()
    points = await ts.query("AS01", "AS01-DET-01", "dose_rate",
                            start - timedelta(seconds=1), start + timedelta(seconds=130))
    assert [p.value for p in points] == [0.1, 0.2]
    assert pipe.stats.written == 2
    assert pipe.stats.downsampled == 38
