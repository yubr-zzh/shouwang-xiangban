from datetime import datetime, timedelta

from .agent import Agent, State
from .mock import sample_box


def run_demo(agent: Agent, now: datetime) -> bool:
    print("\n=== 第一幕：用药提醒与登记盒确认 ===", flush=True)
    agent.remind(now)
    agent.devices.camera.frame = sample_box()
    agent.confirm(now, image=True)
    if agent.state == State.WAIT_CONFIRM:
        print("模型未通过单帧确认，模拟本人口头补充后再次确认。", flush=True)
        agent.confirm(now, "我已确认，这是登记的药盒。", image=True)
    agent.devices.camera.frame = None
    medication_used_model = agent.state == State.IDLE
    if not medication_used_model:
        now += timedelta(seconds=agent.settings.confirm_seconds)
        agent.tick(now, schedule=False)
    agent.devices.camera.score = 0.0

    print("\n=== 第二幕：静止触发问询，收到回应 ===", flush=True)
    now += timedelta(seconds=agent.settings.inactive_seconds)
    agent.observe_motion(now)
    agent.tick(now, schedule=False)
    agent.devices.microphone.replies.append("我没事")
    agent.listen(now)
    check_used_model = agent.state == State.IDLE
    if not check_used_model:
        agent.resolve_check(now, "demo_manual_fallback")

    print("\n=== 第三幕：多次询问，无回应后通知 ===", flush=True)
    now += timedelta(seconds=agent.settings.inactive_seconds)
    agent.observe_motion(now)
    agent.tick(now, schedule=False)
    for _ in range(agent.settings.check_attempts):
        now += timedelta(seconds=agent.settings.check_interval_seconds)
        agent.tick(now, schedule=False)
    # 独立的模拟场景从有人活动重新开始。
    agent.devices.camera.score = agent.settings.motion_threshold
    agent.observe_motion(now)

    print("\n=== 第四幕：云游西湖，发送语音明信片 ===", flush=True)
    agent.input(now, "去西湖")
    agent.input(now, "放慢")
    agent.input(now, "这一站有什么可看的？")
    for _ in range(len(agent.tours["west_lake"].stops)):
        agent.input(now, "下一站")
    agent.input(now, "发送明信片")
    agent.summary(now)
    now += timedelta(seconds=agent.settings.family_retry_seconds)
    agent.tick(now, schedule=False)
    print(f"\n事件日志：{agent.journal.events.resolve()}\n模拟家庭收件箱：{agent.journal.inbox.resolve()}", flush=True)
    return medication_used_model and check_used_model
