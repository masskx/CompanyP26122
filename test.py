"""
G-HMES MQTT 联调测试脚本

用法:
    python test.py [监听秒数，默认 30] [--full] [--sample]

    默认只打印每条消息的单行摘要(主题/大小/结构)；
    --full   打印每条完整 JSON；
    --sample 把每个主题的第一条报文另存为 mqtt_samples/<主题>.json，
             并在结束时打印结构预览（signal 只展开第 1 个信号）。

测试内容:
  1. 用给定 broker/账号连接 (clientId 用唯一测试 ID，避免顶掉真正的 ghmes-server)
  2. 订阅 ghmes/# 观察所有真实流量，按主题分类统计
  3. 在专用测试主题 ghmes/test/claude-roundtrip 上做一次发布->订阅回环
  4. 退出时汇总: 连接/鉴权结果、回环结果、各主题消息数、每个主题的样例结构
"""

import json
import os
import sys
import time
import threading
from datetime import datetime

import paho.mqtt.client as mqtt

# 让 Windows 控制台中文正常显示
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------- 开发提供的接入信息 ----------
# 可用环境变量覆盖: set MQTT_HOST=127.0.0.1 & set MQTT_PORT=1883
BROKER_HOST = os.environ.get("MQTT_HOST", "172.16.103.16")
BROKER_PORT = int(os.environ.get("MQTT_PORT", "1883"))
USERNAME = "user"
PASSWORD = "123"

# 真服务端用 "ghmes-server" 这个 clientId；测试端若同名会把它顶下线，故加后缀。
CLIENT_ID = f"ghmes-test-{os.getpid()}"

# ---------- 话题 (来自开发) ----------
TOPICS = {
    "server_status": "ghmes/server/status",
    "device_data": "ghmes/device/%s",   # %s 为设备编号
    "signal": "ghmes/signal",
    "alarm": "ghmes/alarm",
    "cmd_request": "ghmes/cmd/request",     # 客户端发布 -> 服务器订阅
    "cmd_response": "ghmes/cmd/response",   # 服务器发布 -> 客户端订阅
    "conn_changed": "ghmes/connection/changed",
}

SELF_TEST_TOPIC = "ghmes/test/claude-roundtrip"

SECONDS = 30
SHOW_FULL = False
SAMPLE = False
for a in sys.argv[1:]:
    if a == "--full":
        SHOW_FULL = True
    elif a == "--sample":
        SAMPLE = True
    elif a.isdigit():
        SECONDS = int(a)

SAMPLE_DIR = "mqtt_samples"

lock = threading.Lock()
stats = {
    "connected": False,
    "connack_rc": None,
    "count": 0,
    "by_topic": {},
    "first_sample": {},
}
roundtrip_received = False


def rc_value(reason_code) -> int:
    """paho 2.x 的 ReasonCode 不能直接 int()，取其 value。"""
    return int(getattr(reason_code, "value", reason_code))


def summarize(topic: str, payload: bytes) -> str:
    """一行摘要: JSON 就描述结构，否则显示前 80 字符。"""
    text = payload.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except Exception:
        preview = text.replace("\n", " ")[:80]
        return f"非JSON: {preview}"
    if isinstance(obj, list):
        keys = sorted(obj[0].keys()) if obj and isinstance(obj[0], dict) else []
        return f"list[{len(obj)}] keys={keys}"
    if isinstance(obj, dict):
        return f"dict keys={sorted(obj.keys())}"
    return f"{type(obj).__name__}: {obj}"


def dump_full(payload: bytes) -> str:
    text = payload.decode("utf-8", errors="replace")
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except Exception:
        return text


def sample_preview(topic: str, payload: bytes) -> str:
    """--sample 模式下的可读预览: signal 只展开第 1 个信号，其他整个打印。"""
    text = payload.decode("utf-8", errors="replace")
    try:
        obj = json.loads(text)
    except Exception:
        return text

    if topic.endswith("/signal") and isinstance(obj, list):
        total_ch = sum(len(s.get("channels", [])) for s in obj if isinstance(s, dict))
        out = [f"    list[{len(obj)}] 信号, 共 {total_ch} 个通道:"]
        for s in obj:
            out.append(
                f"      {s.get('signalCode','?'):<8} {s.get('signalName','?'):<16} "
                f"biz={s.get('bizSystem','?'):<8} channels={len(s.get('channels', []))}"
            )
        if obj:
            out.append("\n    第 1 个信号的完整结构:")
            out.append("\n".join("    " + ln for ln in json.dumps(obj[0], ensure_ascii=False, indent=2).splitlines()))
        return "\n".join(out)

    lines = json.dumps(obj, ensure_ascii=False, indent=2).splitlines()
    if len(lines) <= 80:
        return "\n".join("    " + ln for ln in lines)
    return "\n".join("    " + ln for ln in lines[:80]) + f"\n    ... (共 {len(lines)} 行，完整内容见文件)"


def save_samples() -> None:
    """把每个主题的第一条报文格式化存盘，并打印预览。"""
    if not stats["first_sample"]:
        print("   本次监听没收到消息，无样例可保存")
        return
    os.makedirs(SAMPLE_DIR, exist_ok=True)
    print(f"\n===== 样例报文 (完整 JSON 已存到 {SAMPLE_DIR}/) =====")
    for topic, payload in stats["first_sample"].items():
        filename = topic.replace("/", "_") + ".json"
        path = os.path.join(SAMPLE_DIR, filename)
        with open(path, "w", encoding="utf-8") as f:
            f.write(dump_full(payload))
        print(f"\n--- {topic}  ({len(payload)}B) -> {path}")
        print(sample_preview(topic, payload))


def on_connect(client, userdata, flags, reason_code, properties):
    with lock:
        stats["connected"] = True
        stats["connack_rc"] = rc_value(reason_code)
    print(f"[CONNECT] rc={reason_code} session_present={flags.session_present}")
    if rc_value(reason_code) == 0:
        client.subscribe("ghmes/#", qos=0)
        print("[SUB] ghmes/#  (通配，覆盖全部业务主题)")


def on_disconnect(client, userdata, flags, reason_code, properties):
    with lock:
        stats["connected"] = False
    print(f"[DISCONNECT] rc={reason_code}")


def on_message(client, userdata, msg):
    global roundtrip_received
    with lock:
        stats["count"] += 1
        stats["by_topic"][msg.topic] = stats["by_topic"].get(msg.topic, 0) + 1
        if msg.topic not in stats["first_sample"]:
            stats["first_sample"][msg.topic] = msg.payload
    if msg.topic == SELF_TEST_TOPIC:
        with lock:
            roundtrip_received = True

    ts = datetime.now().strftime("%H:%M:%S")
    print(f"  [{ts}] {msg.topic:<32} {len(msg.payload):>6}B  {summarize(msg.topic, msg.payload)}")
    if SHOW_FULL:
        print(dump_full(msg.payload))


def main():
    print("===== G-HMES MQTT 测试 =====")
    print(f"broker   : tcp://{BROKER_HOST}:{BROKER_PORT}")
    print(f"clientId : {CLIENT_ID} (测试用，避免顶掉 ghmes-server)")
    print(f"username : {USERNAME}")
    mode = "sample 样例" if SAMPLE else ("full 全量" if SHOW_FULL else "摘要")
    print(f"监听时长 : {SECONDS}s   打印模式: {mode}")
    print("=" * 32)

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=CLIENT_ID,
        protocol=mqtt.MQTTv311,
    )
    client.username_pw_set(USERNAME, PASSWORD)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message

    t0 = time.time()
    try:
        client.connect(BROKER_HOST, BROKER_PORT, keepalive=30)
    except Exception as e:
        print(f"[ERROR] 连接失败: {type(e).__name__}: {e}")
        return 1

    client.loop_start()

    for _ in range(50):  # 最多等 5s 完成握手
        with lock:
            if stats["connected"]:
                break
        time.sleep(0.1)

    with lock:
        connected_ok = stats["connected"] and stats["connack_rc"] == 0
    if not connected_ok:
        print("[ERROR] 连接/鉴权失败，退出")
        client.loop_stop()
        return 2

    # 发布->订阅回环
    token = f"ping-{int(time.time())}-{os.getpid()}"
    client.publish(SELF_TEST_TOPIC, json.dumps({"test": token}), qos=0)
    print(f"[PUB] {SELF_TEST_TOPIC} <- {token}")

    # 监听计时
    try:
        for remain in range(SECONDS, 0, -1):
            time.sleep(1)
            with lock:
                print(
                    f"\r[监听中] 剩余 {remain:>3}s | 已收到 {stats['count']} 条 | 连接={'是' if stats['connected'] else '否'}",
                    end="", flush=True,
                )
        print()
    except KeyboardInterrupt:
        print("\n[INFO] 手动中断")

    client.loop_stop()
    client.disconnect()
    elapsed = time.time() - t0

    # ---------- 汇总 ----------
    print("\n===== 结果汇总 =====")
    print(f"1. 连接+鉴权      : {'✅ 成功' if connected_ok else '❌ 失败'}  (connack rc={stats['connack_rc']})")
    print(f"2. 发布->订阅回环 : {'✅ 成功' if roundtrip_received else '❌ 未收到'}")
    print(f"3. 监听 {elapsed:.1f}s 共收到 {stats['count']} 条消息")
    if stats["by_topic"]:
        print("   按主题:")
        for t, c in sorted(stats["by_topic"].items(), key=lambda x: -x[1]):
            print(f"     {c:>5}  {t}")
            if not SHOW_FULL:
                print(f"            └─ 结构: {summarize(t, stats['first_sample'][t])}")
    else:
        print("   按主题: 无消息 (broker 上当前可能没有设备在推数据)")

    # 对照开发的规范，检查哪些话题实际有流量
    print("\n4. 规范话题实际覆盖率:")
    seen = set(stats["by_topic"])
    for name, topic in TOPICS.items():
        hit = topic in seen or (topic.endswith("/%s") and any(t.startswith("ghmes/device/") for t in seen))
        print(f"     {'✅' if hit else '— '} {name:<14} {topic}")

    if SAMPLE:
        save_samples()

    return 0 if connected_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
