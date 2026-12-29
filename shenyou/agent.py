from datetime import datetime, timedelta
from enum import StrEnum

from .config import Settings
from .journal import Journal, records
from .journey import Tour
from .model import Decisions, Observation
from .ports import Devices


class State(StrEnum):
    IDLE = "IDLE"
    MEDICATION_REMIND = "MEDICATION_REMIND"
    WAIT_CONFIRM = "WAIT_CONFIRM"
    CHECK_IN = "CHECK_IN"
    ESCALATE = "ESCALATE"
    CHAT = "CHAT"
    JOURNEY = "JOURNEY"


SUMMARY_EVENTS = {
    "medication_confirmed": "已完成用药确认交互",
    "medication_unconfirmed": "用药提醒后未收到确认",
    "check_resolved": "询问后已回应",
    "check_escalated": "多次询问未收到回应",
}


class Agent:
    def __init__(self, settings: Settings, devices: Devices, journal: Journal,
                 decisions: Decisions, tours: dict[str, Tour], now: datetime):
        self.settings = settings
        self.devices = devices
        self.journal = journal
        self.decisions = decisions
        self.tours = tours
        self.state = State.IDLE
        self.paused = False
        self.last_activity = now
        self.next_check_after = now
        self.motion_available = False
        self.deadline: datetime | None = None
        self.check_times: list[str] = []
        self.next_delivery = now
        self.tour: Tour | None = None
        self.stop_index = 0
        self.slow = False
        self.postcard_tour: str | None = None
        self.scheduled = {
            entry["slot"] for entry in records(journal.events) if entry["event"] == "schedule_fired"
        }
        self.retention_date = now.date()
        self.journal.prune(now, settings.retention_days)

    def transition(self, now: datetime, state: State, reason: str) -> None:
        if self.state != state:
            self.journal.write(now, "transition", previous=self.state, state=state, reason=reason)
            self.state = state
        self.deadline = None

    def prompt(self, text: str, *, image=None, slow: bool = False) -> None:
        self.devices.display.show(text, image)
        self.devices.speaker.say(text, slow=slow)

    def pause(self, now: datetime) -> None:
        self.paused = True
        self.devices.camera.stop()
        self.devices.microphone.stop()
        self.devices.speaker.stop()
        self.motion_available = False
        self.check_times.clear()
        self.tour = None
        self.postcard_tour = None
        self.transition(now, State.IDLE, "privacy_pause")
        self.journal.write(now, "capture_paused")
        self.devices.display.show("采集已暂停")

    def resume(self, now: datetime) -> None:
        self.paused = False
        self.last_activity = now
        self.next_check_after = now
        self.motion_available = False
        self.journal.write(now, "capture_resumed")
        self.devices.display.show("已恢复")

    def clear(self, now: datetime) -> None:
        self.pause(now)
        self.journal.clear()
        self.scheduled.clear()
        self.devices.display.show("采集已暂停，事件与家庭收件箱已清除")

    def observe_motion(self, now: datetime) -> None:
        if self.paused:
            return
        score = self.devices.camera.motion()
        self.motion_available = score is not None
        if score is not None and score >= self.settings.motion_threshold:
            self.last_activity = now

    def remind(self, now: datetime) -> None:
        if self.paused or self.state in {State.WAIT_CONFIRM, State.CHECK_IN}:
            return
        self.devices.speaker.music(None)
        self.tour = None
        self.transition(now, State.MEDICATION_REMIND, "scheduled_medication")
        self.prompt("到您设置的用药提醒时间了。请说已确认，或展示登记药盒。")
        self.transition(now, State.WAIT_CONFIRM, "reminder_issued")
        self.deadline = now + timedelta(seconds=self.settings.confirm_seconds)

    def start_check(self, now: datetime) -> None:
        self.transition(now, State.CHECK_IN, "inactivity_signal")
        self.check_times.clear()
        self.ask_check(now)

    def ask_check(self, now: datetime) -> None:
        self.check_times.append(now.isoformat())
        self.journal.write(now, "check_prompt", attempt=len(self.check_times))
        self.prompt("您好，想确认您方便回应吗？可以说我没事。")
        self.deadline = now + timedelta(seconds=self.settings.check_interval_seconds)

    def tick(self, now: datetime, *, schedule: bool = True) -> None:
        if now.date() != self.retention_date:
            self.journal.prune(now, self.settings.retention_days)
            self.scheduled = {slot for slot in self.scheduled if slot.startswith(str(now.date()))}
            self.retention_date = now.date()
        if self.paused:
            return
        if schedule:
            minute = now.strftime("%H:%M")
            if minute in self.settings.medication_times and self.state not in {State.CHECK_IN, State.WAIT_CONFIRM}:
                self.fire_once(now, "medication", self.remind)
            if minute == self.settings.summary_time:
                self.fire_once(now, "summary", self.summary)
        if self.deadline is not None and now >= self.deadline:
            if self.state == State.WAIT_CONFIRM:
                self.journal.write(now, "medication_unconfirmed")
                self.journal.enqueue(now, {"kind": "medication_unconfirmed", "time": now.isoformat()})
                self.transition(now, State.IDLE, "confirmation_timeout")
            elif self.state == State.CHECK_IN:
                if len(self.check_times) < self.settings.check_attempts:
                    self.ask_check(now)
                else:
                    self.transition(now, State.ESCALATE, "check_attempts_exhausted")
                    self.journal.write(now, "check_escalated", attempts=len(self.check_times))
                    self.journal.enqueue(now, {
                        "kind": "check_no_response", "last_activity": self.last_activity.isoformat(),
                        "prompts": list(self.check_times),
                    })
                    self.next_check_after = now + timedelta(seconds=self.settings.inactive_seconds)
                    self.transition(now, State.IDLE, "notification_queued")
            elif self.state == State.JOURNEY:
                self.next_stop(now)
        if self.state == State.IDLE and self.motion_available and now >= self.next_check_after:
            inactive = (now - self.last_activity).total_seconds()
            if inactive >= self.settings.inactive_seconds:
                self.start_check(now)
        self.deliver(now)

    def fire_once(self, now: datetime, kind: str, callback) -> None:
        slot = f"{now:%Y-%m-%dT%H:%M}:{kind}"
        if slot not in self.scheduled:
            self.journal.write(now, "schedule_fired", slot=slot)
            self.scheduled.add(slot)
            callback(now)

    def listen(self, now: datetime) -> None:
        if not self.paused:
            text = self.devices.microphone.listen().strip()
            if text:
                self.input(now, text)

    def assess(self, now: datetime, task: str, text: str = "", *, image: bool = False, context: str = ""):
        if self.paused:
            return None
        frame = self.devices.camera.capture() if image else None
        if not text and frame is None and task in {"medication", "check_in"}:
            return None
        self.journal.write(now, "observation", task=task, frame=frame is not None, speech=bool(text))
        return self.decisions.assess(Observation(task, now, self.state, text, frame, context))

    def confirm(self, now: datetime, text: str = "", *, image: bool = False) -> None:
        if self.paused or self.state != State.WAIT_CONFIRM:
            return
        decision = self.assess(now, "medication", text, image=image, context=self.settings.registered_box)
        if decision and decision.conclusion == "confirmed" and decision.action == "record":
            self.journal.write(now, "medication_confirmed")
            self.prompt("已记录本次确认。")
            self.transition(now, State.IDLE, "model_confirmed")
        else:
            self.journal.write(now, "confirmation_followup")
            self.prompt("这次还没有确认。请再说一次，或展示登记药盒。")

    def input(self, now: datetime, text: str) -> None:
        if self.paused or not text.strip():
            return
        text = text.strip()
        if self.state == State.WAIT_CONFIRM:
            self.confirm(now, text)
            return
        if self.state == State.CHECK_IN:
            decision = self.assess(now, "check_in", text)
            if decision and decision.conclusion == "responded" and decision.action == "record":
                self.resolve_check(now, "model_response")
            else:
                # 模糊语音走追问，从这次互动之后重新计算连续无回应。
                self.journal.write(now, "check_followup")
                self.check_times.clear()
                self.ask_check(now)
            return
        command = text.rstrip("。！!？?")
        if command in {"发明信片", "发送明信片"}:
            self.send_postcard(now)
            return
        if self.state == State.JOURNEY and command in {"停", "停一下", "停止", "结束", "结束旅程"}:
            self.finish_tour(now)
            return
        if self.state == State.JOURNEY and command in {"放慢", "慢一点", "说慢一点"}:
            self.slow = True
            self.show_stop(now)
            return
        if self.state == State.JOURNEY and command in {"下一站", "继续"}:
            self.next_stop(now)
            return
        for tour in self.tours.values():
            aliases = (tour.title, *tour.aliases)
            if any(command == alias or command in {f"去{alias}", f"去{alias}看看", f"换到{alias}", f"云游{alias}"}
                   for alias in aliases):
                self.start_tour(now, tour)
                return
        if self.state == State.JOURNEY and self.tour:
            stop = self.tour.stops[self.stop_index]
            decision = self.assess(now, "journey", text, context=f"{self.tour.title} · {stop.title}。{stop.narration}")
            # 保留当前景图，问答结束后继续本段。
            self.prompt(self.generated(decision) or stop.narration, image=stop.image, slow=self.slow)
            self.set_stop_deadline(now)
            return
        self.transition(now, State.CHAT, "conversation")
        decision = self.assess(now, "chat", text)
        reply = self.generated(decision) or "我现在连不上陪聊服务，可以稍后再试。"
        self.prompt(f"我是桌面 AI 伙伴。{reply}")
        self.transition(now, State.IDLE, "conversation_turn_complete")

    @staticmethod
    def generated(decision) -> str:
        return decision.utterance if decision and decision.action == "generate" else ""

    def resolve_check(self, now: datetime, source: str) -> None:
        if self.paused or self.state != State.CHECK_IN:
            return
        self.last_activity = now
        self.journal.write(now, "check_resolved",
                           attempts=len(self.check_times), source=source)
        self.transition(now, State.IDLE, "interaction_cancelled_escalation")

    def summary(self, now: datetime) -> None:
        entries = []
        for entry in records(self.journal.events):
            local_time = datetime.fromisoformat(entry["time"]).astimezone(now.tzinfo)
            if local_time.date() == now.date() and entry["event"] in SUMMARY_EVENTS:
                entries.append({"time": local_time.strftime("%H:%M"), "event": SUMMARY_EVENTS[entry["event"]]})
        self.journal.enqueue(now, {"kind": "daily_summary", "date": now.date().isoformat(), "entries": entries})

    def start_tour(self, now: datetime, tour: Tour) -> None:
        self.tour = tour
        self.postcard_tour = None
        self.stop_index = 0
        self.slow = False
        self.transition(now, State.JOURNEY, "destination_selected")
        self.devices.speaker.music(tour.music)
        self.show_stop(now)

    def set_stop_deadline(self, now: datetime) -> None:
        delay = self.settings.journey_slow_seconds if self.slow else self.settings.journey_stop_seconds
        self.deadline = now + timedelta(seconds=delay)

    def show_stop(self, now: datetime) -> None:
        if self.tour:
            stop = self.tour.stops[self.stop_index]
            self.journal.write(now, "journey_stop", number=self.stop_index + 1)
            self.prompt(f"{self.tour.title} · {stop.title}\n{stop.narration}", image=stop.image, slow=self.slow)
            self.set_stop_deadline(now)

    def next_stop(self, now: datetime) -> None:
        if self.tour and self.stop_index + 1 < len(self.tour.stops):
            self.stop_index += 1
            self.show_stop(now)
        else:
            self.finish_tour(now)

    def finish_tour(self, now: datetime) -> None:
        if self.tour is None:
            return
        title = self.tour.title
        self.tour = None
        self.devices.speaker.music(None)
        result = self.assess(now, "postcard", context=title)
        if self.generated(result):
            self.devices.speaker.say("旅程寄语。 " + result.utterance, slow=True)
        self.postcard_tour = title
        self.journal.write(now, "postcard_ready", model_preview=bool(self.generated(result)))
        self.prompt("说发送明信片，可以给家人发一段这趟旅程的问候。")
        self.transition(now, State.IDLE, "journey_finished")

    def send_postcard(self, now: datetime) -> None:
        if self.postcard_tour:
            self.journal.enqueue(now, {"kind": "postcard", "tour": self.postcard_tour})
            self.postcard_tour = None
            self.prompt("明信片已加入发送队列。")
            self.deliver(now)

    def deliver(self, now: datetime) -> None:
        if now < self.next_delivery:
            return
        self.next_delivery = now + timedelta(seconds=self.settings.family_retry_seconds)
        for entry in self.journal.pending():
            event_id = entry["notification_id"]
            summary = entry["summary"]
            try:
                audio = None
                if summary["kind"] == "postcard":
                    audio = self.devices.speaker.postcard(f"今天我体验了{summary['tour']}。想和您分享这趟旅行，祝您今天愉快。")
                self.devices.family.send(event_id, summary, audio)
            except (OSError, ValueError) as error:
                self.journal.write(now, "family_deferred", notification_id=event_id, error=type(error).__name__)
                continue
            self.journal.write(now, "family_sent", notification_id=event_id)
