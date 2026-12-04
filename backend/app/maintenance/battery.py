"""Agent judgement for battery voltage (no fixed thresholds).

The rule layer only turns mains-loss intervals into events and computes voltage statistics
(current, last month, last year, duration). This module asks the model whether the voltage
behaviour looks abnormal and which preset action should be primary. The model never sees the
raw 24 h series and never invents an interval; the event's interval is already fixed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

SYSTEM = """你是核电站固定监测站的备电分析助手。规则层已经给定一次市电丢失事件和电压统计，
你只判断“这次事件的电压表现是否异常”，并选择一个候选动作。

要求：
1. 只依据给定事实，不得编造数值、时间或设备。
2. 没有固定阈值；结合本月同期、去年同期和事件时长判断趋势是否异常。
3. 如果数据不足（电压为空或历史为空），anomaly=false，不要强行判断。
4. primary_action 必须从 candidate_actions 中选择，不得编造。
5. 只输出一个 JSON 对象：
   {"anomaly": true/false, "severity": "watch"|"inspect",
    "reason": "不超过 300 字的说明", "primary_action": "候选动作 code"}
"""


class BatteryJudgement(BaseModel):
    anomaly: bool
    severity: Literal["watch", "inspect"] = "watch"
    reason: str = Field(default="", max_length=300)
    primary_action: str | None = None


class BatteryAnalyst:
    def __init__(self, llm, timeout: float = 30.0) -> None:
        self.llm = llm
        self.timeout = timeout

    async def judge(self, evidence: dict, candidates: list[str]) -> dict | None:
        if self.llm is None or not candidates:
            return None
        messages = [
            SystemMessage(SYSTEM),
            HumanMessage("事实：\n```json\n" +
                         json.dumps({**evidence, "candidate_actions": candidates},
                                    ensure_ascii=False, indent=1) + "\n```"),
        ]
        try:
            reply = await asyncio.wait_for(self.llm.ainvoke(messages), self.timeout)
            text = reply.content if isinstance(reply.content, str) else str(reply.content)
            text = text.strip()
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
            verdict = BatteryJudgement.model_validate(json.loads(text))
            if verdict.anomaly and verdict.primary_action not in candidates:
                logger.info("battery judgement rejected: action %r not in candidates",
                            verdict.primary_action)
                return None
            if verdict.anomaly and not verdict.primary_action:
                logger.info("battery judgement rejected: anomaly without action")
                return None
            return verdict.model_dump()
        except Exception as exc:
            logger.info("battery judgement unavailable: %s: %s", type(exc).__name__, exc)
            return None
