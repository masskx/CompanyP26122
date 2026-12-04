import pytest
from langchain_core.messages import AIMessage

from app.maintenance.battery import BatteryAnalyst

EVIDENCE = {"site_id": "AS01", "equipment_id": "AS01-BAT-01",
            "current": {"mean": 11.8}, "last_month": {"mean": 12.2},
            "last_year": {"mean": 12.1}, "duration_minutes": 30}
CANDIDATES = ["backup.check_mains_supply", "backup.capacity_test"]


class FakeLLM:
    def __init__(self, text: str) -> None:
        self.text = text

    async def ainvoke(self, messages):
        return AIMessage(content=self.text)


@pytest.mark.anyio
async def test_agent_can_upgrade_voltage_with_a_candidate_action():
    llm = FakeLLM('{"anomaly": true, "severity": "inspect", '
                  '"reason": "电压较历史同期下降明显", '
                  '"primary_action": "backup.capacity_test"}')
    verdict = await BatteryAnalyst(llm).judge(EVIDENCE, CANDIDATES)
    assert verdict is not None
    assert verdict["anomaly"] is True and verdict["severity"] == "inspect"
    assert verdict["primary_action"] == "backup.capacity_test"


@pytest.mark.anyio
async def test_agent_cannot_invent_an_action():
    llm = FakeLLM('{"anomaly": true, "severity": "inspect", '
                  '"reason": "x", "primary_action": "backup.replace_everything"}')
    assert await BatteryAnalyst(llm).judge(EVIDENCE, CANDIDATES) is None


@pytest.mark.anyio
async def test_no_llm_or_no_candidates_is_a_noop():
    assert await BatteryAnalyst(None).judge(EVIDENCE, CANDIDATES) is None
    assert await BatteryAnalyst(FakeLLM("{}")).judge(EVIDENCE, []) is None


@pytest.mark.anyio
async def test_malformed_or_fenced_json():
    assert await BatteryAnalyst(FakeLLM("not json")).judge(EVIDENCE, CANDIDATES) is None
    llm = FakeLLM('```json\n{"anomaly": false, "reason": "正常"}\n```')
    verdict = await BatteryAnalyst(llm).judge(EVIDENCE, CANDIDATES)
    assert verdict is not None and verdict["anomaly"] is False


@pytest.mark.anyio
async def test_anomaly_without_action_and_invalid_severity_are_rejected():
    assert await BatteryAnalyst(FakeLLM(
        '{"anomaly": true, "reason": "x", "primary_action": null}'
    )).judge(EVIDENCE, CANDIDATES) is None
    assert await BatteryAnalyst(FakeLLM(
        '{"anomaly": true, "severity": "critical", "reason": "x", '
        '"primary_action": "backup.capacity_test"}'
    )).judge(EVIDENCE, CANDIDATES) is None


@pytest.mark.anyio
async def test_model_exception_or_timeout_is_a_noop():
    class Boom:
        async def ainvoke(self, messages):
            raise RuntimeError("model down")

    assert await BatteryAnalyst(Boom()).judge(EVIDENCE, CANDIDATES) is None

    class Slow:
        async def ainvoke(self, messages):
            import asyncio
            await asyncio.sleep(0.2)
            return AIMessage(content='{"anomaly": false}')

    assert await BatteryAnalyst(Slow(), timeout=0.01).judge(EVIDENCE, CANDIDATES) is None
