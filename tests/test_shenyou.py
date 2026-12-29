from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import unittest
from unittest.mock import patch

from shenyou.agent import Agent, State
from shenyou.config import Settings
from shenyou.demo import run_demo
from shenyou.journal import FileInbox, Journal, records
from shenyou.journey import load_tours
from shenyou.mock import MockCamera, MockMicrophone, MockModel, TerminalDisplay, TerminalSpeaker, sample_box
from shenyou.model import Decisions, Judgment, MiniCPM, Observation
from shenyou.ports import Devices


ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 29, 9, tzinfo=timezone.utc)


class TimeoutModel(MockModel):
    def infer(self, observation):
        raise TimeoutError


class LowConfidenceModel(MockModel):
    def infer(self, observation):
        return self.result("confirmed", "record", "不确定", 0.20)


class InvalidModel(MockModel):
    def infer(self, observation):
        return {"conclusion": "confirmed", "confidence": 0.98}


class OfflineInbox(FileInbox):
    def __init__(self, journal):
        super().__init__(journal)
        self.online = False

    def send(self, event_id, summary, audio=None):
        if not self.online:
            raise ConnectionError
        super().send(event_id, summary, audio)


class TrackingCamera(MockCamera):
    def __init__(self):
        super().__init__(frame=sample_box(), score=0)
        self.captures = 0
        self.samples = 0
        self.stops = 0

    def capture(self):
        self.captures += 1
        return super().capture()

    def motion(self):
        self.samples += 1
        return super().motion()

    def stop(self):
        self.stops += 1


class AgentTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.journal = Journal(Path(temp))
        self.settings = replace(Settings.load(ROOT / "config.example.json"),
                                inactive_seconds=10, check_interval_seconds=4,
                                family_retry_seconds=2, confirm_seconds=8)
        self.tours = load_tours(ROOT / "assets/journeys/manifest.json")
        self.camera = TrackingCamera()
        self.microphone = MockMicrophone()
        self.enterContext(redirect_stdout(StringIO()))

    def agent(self, model=None, family=None):
        devices = Devices(self.camera, self.microphone, TerminalDisplay(), TerminalSpeaker(),
                          family or FileInbox(self.journal))
        decisions = Decisions(model or MockModel(), self.settings, self.journal)
        return Agent(self.settings, devices, self.journal, decisions, self.tours, NOW)

    def events(self, kind=None):
        return [e for e in records(self.journal.events) if kind is None or e["event"] == kind]

    def trigger_inactivity(self, agent):
        now = NOW + timedelta(seconds=self.settings.inactive_seconds)
        agent.observe_motion(now)
        agent.tick(now, schedule=False)
        self.assertEqual(agent.state, State.CHECK_IN)
        return now

    def test_four_act_demo(self):
        agent = self.agent()
        run_demo(agent, NOW)
        self.assertEqual(agent.state, State.IDLE)
        self.assertEqual(len(self.events("medication_confirmed")), 1)
        self.assertEqual(len(self.events("check_resolved")), 1)
        self.assertEqual(len(self.events("check_escalated")), 1)
        self.assertEqual(len(self.events("postcard_ready")), 1)
        self.assertEqual([entry["summary"]["kind"] for entry in records(self.journal.inbox)],
                         ["check_no_response", "postcard", "daily_summary"])

    def test_image_confirmation_and_state_trace(self):
        agent = self.agent()
        agent.remind(NOW)
        agent.confirm(NOW, image=True)
        self.assertEqual([e["state"] for e in self.events("transition")],
                         ["MEDICATION_REMIND", "WAIT_CONFIRM", "IDLE"])
        self.assertEqual(self.events("model_request")[0]["request"]["image_count"], 1)
        self.assertEqual(self.events("model_response")[0]["policy_action"], "record")
        self.assertEqual(self.camera.captures, 1)

    def test_medication_rejects_mismatch_and_only_alerts_after_timeout(self):
        agent = self.agent()
        agent.remind(NOW)
        self.camera.frame = sample_box(matches=False)
        agent.confirm(NOW, image=True)
        self.assertEqual(agent.state, State.WAIT_CONFIRM)
        self.assertFalse(self.events("family_queued"))
        agent.tick(NOW + timedelta(seconds=self.settings.confirm_seconds), schedule=False)
        self.assertEqual(self.events("family_queued")[0]["summary"]["kind"], "medication_unconfirmed")

    def test_spoken_medication_and_daily_schedule_are_distinct(self):
        agent = self.agent()
        agent.tick(NOW)
        agent.tick(NOW + timedelta(seconds=1))
        agent.input(NOW, "已确认")
        self.assertEqual(len(self.events("schedule_fired")), 1)
        self.assertEqual(len(self.events("medication_confirmed")), 1)
        self.assertEqual(self.camera.captures, 0)
        agent.tick(NOW.replace(hour=20))
        summaries = self.events("family_queued")
        self.assertEqual(summaries[0]["summary"]["entries"], [{"time": "09:00", "event": "已完成用药确认交互"}])

    def test_no_response_escalates_after_all_attempts(self):
        agent = self.agent()
        now = self.trigger_inactivity(agent)
        for index in range(self.settings.check_attempts):
            self.assertFalse(self.events("family_queued"))
            self.assertEqual(len(self.events("check_prompt")), index + 1)
            now += timedelta(seconds=self.settings.check_interval_seconds)
            agent.tick(now, schedule=False)
        alert = self.events("family_queued")[0]["summary"]
        self.assertEqual(alert["kind"], "check_no_response")
        self.assertEqual(alert["last_activity"], NOW.isoformat())
        self.assertEqual(len(alert["prompts"]), self.settings.check_attempts)
        self.assertFalse(self.events("model_request"))

    def test_reply_cancels_false_trigger(self):
        agent = self.agent()
        now = self.trigger_inactivity(agent)
        self.microphone.replies.append("我没事")
        agent.listen(now)
        self.assertEqual(agent.state, State.IDLE)
        self.assertEqual(self.events("check_resolved")[0]["source"], "model_response")
        self.assertFalse(self.events("family_queued"))

    def test_ambiguous_reply_restarts_silence_count(self):
        agent = self.agent()
        now = self.trigger_inactivity(agent)
        agent.tick(now + timedelta(seconds=4), schedule=False)
        agent.input(now + timedelta(seconds=5), "嗯？")
        self.assertEqual(agent.state, State.CHECK_IN)
        self.assertEqual(len(agent.check_times), 1)
        self.assertEqual(len(self.events("check_followup")), 1)
        self.assertFalse(self.events("family_queued"))
        agent.resolve_check(now + timedelta(seconds=5), "manual_button")
        self.assertEqual(agent.state, State.IDLE)

    def test_timeout_retries_then_keeps_local_prompt(self):
        agent = self.agent(TimeoutModel())
        agent.remind(NOW)
        agent.confirm(NOW, "已确认")
        errors = self.events("model_error")
        self.assertEqual(len(errors), self.settings.model_attempts)
        self.assertTrue(errors[0]["will_retry"])
        self.assertFalse(errors[-1]["will_retry"])
        self.assertEqual(self.events("model_fallback")[0]["reason"], "unavailable")
        self.assertEqual(agent.state, State.WAIT_CONFIRM)
        self.assertEqual(len(self.events("confirmation_followup")), 1)

    def test_invalid_or_low_confidence_prompts_again(self):
        for model, reason in [(InvalidModel(), "invalid_response"), (LowConfidenceModel(), "low_confidence")]:
            with self.subTest(model=model):
                self.journal.clear()
                agent = self.agent(model)
                agent.remind(NOW)
                agent.confirm(NOW, "已确认")
                self.assertEqual(self.events("model_fallback")[0]["reason"], reason)
                self.assertEqual(agent.state, State.WAIT_CONFIRM)
                self.assertFalse(self.events("medication_confirmed"))

    def test_outbox_survives_restart_and_deduplicates(self):
        sink = OfflineInbox(self.journal)
        agent = self.agent(family=sink)
        agent.summary(NOW)
        agent.deliver(NOW)
        queued = self.journal.pending()[0]
        self.assertEqual(len(self.events("family_deferred")), 1)
        sink.online = True
        agent = self.agent(family=sink)
        agent.deliver(NOW)
        agent.deliver(NOW + timedelta(seconds=30))
        self.assertEqual(self.journal.pending(), [])
        self.assertEqual([record["notification_id"] for record in records(self.journal.inbox)],
                         [queued["notification_id"]])
        sink.send(queued["notification_id"], queued["summary"])
        self.assertEqual(len(records(self.journal.inbox)), 1)

    def test_pause_stops_capture_and_no_raw_payload_is_logged(self):
        agent = self.agent()
        agent.remind(NOW)
        text = "已确认。测试原始转写仅用于检查隐私"
        agent.confirm(NOW, text, image=True)
        agent.pause(NOW)
        agent.observe_motion(NOW)
        agent.confirm(NOW, image=True)
        self.microphone.replies.append("我没事")
        agent.listen(NOW)
        self.assertEqual(self.camera.captures, 1)
        self.assertEqual(self.camera.samples, 0)
        self.assertEqual(self.camera.stops, 1)
        self.assertEqual(len(self.microphone.replies), 1)
        raw = self.journal.events.read_text("utf-8")
        self.assertNotIn("测试原始转写", raw)
        self.assertNotIn("base64", raw)
        self.assertNotIn("蓝色盒身", raw)
        self.assertIn("[已省略]", raw)

    def test_retention_clear_and_recover_truncated_record(self):
        self.journal.write(NOW - timedelta(days=9), "old")
        self.journal.write(NOW, "recent")
        with self.journal.events.open("ab") as file:
            file.write(b'{"broken":')
        self.journal.write(NOW, "next")
        self.agent()
        self.assertEqual([e["event"] for e in self.events()], ["recent", "next"])
        self.journal.clear()
        self.assertFalse(self.journal.events.exists())
        self.assertFalse(self.journal.inbox.exists())

    def test_journey_requires_explicit_send_and_supports_stop(self):
        agent = self.agent()
        agent.input(NOW, "去西湖")
        agent.input(NOW, "放慢")
        self.assertEqual(agent.deadline, NOW + timedelta(seconds=self.settings.journey_slow_seconds))
        agent.input(NOW, "停止")
        self.assertEqual(agent.state, State.IDLE)
        self.assertTrue(self.events("postcard_ready"))
        self.assertFalse(self.events("family_queued"))
        agent.input(NOW, "发送明信片")
        self.assertEqual(len(self.events("family_queued")), 1)


class ContractTest(unittest.TestCase):
    def test_confidence_accepts_only_unambiguous_alternate_formats(self):
        for given, expected in [("0.90", 0.9), ("90%", 0.9), ("100%", 1.0)]:
            with self.subTest(value=given):
                self.assertEqual(Judgment.parse({"conclusion": "responded", "utterance": "收到。",
                                                 "confidence": given}, "check_in").confidence, expected)
        for given in ["high", "90", 90, "110%", True]:
            with self.subTest(value=given):
                with self.assertRaisesRegex(ValueError, "invalid_confidence"):
                    Judgment.parse({"conclusion": "responded", "utterance": "收到。",
                                    "confidence": given}, "check_in")

    def test_app_maps_validated_judgment_to_policy_action(self):
        reply = {"confidence": 0.8, "utterance": "收到。"}
        self.assertEqual(Judgment.parse({**reply, "conclusion": "confirmed", "action": "ask_again"}, "medication").action,
                         "record")
        self.assertEqual(Judgment.parse({**reply, "conclusion": "responded", "action": "generate"}, "check_in").action,
                         "record")
        self.assertEqual(Judgment.parse({**reply, "conclusion": "uncertain", "action": "notify_family"}, "check_in").action,
                         "ask_again")

    def test_map_wire_format_and_json_response(self):
        client = MiniCPM("fake-test-key", "https://example.test/v1", "test-model",
                         Settings.load(ROOT / "config.example.json"))
        reply = {"conclusion": "confirmed", "confidence": 0.90, "action": "record", "utterance": "已收到确认。"}
        envelope = {"choices": [{"message": {"content": json.dumps(reply)}}]}
        with patch("shenyou.model.https_post", return_value=json.dumps(envelope).encode()) as transport:
            result = client.infer(Observation("medication", NOW, "WAIT_CONFIRM", frame=sample_box()))
        endpoint, payload, _, headers = transport.call_args.args
        content = payload["messages"][1]["content"]
        self.assertEqual(endpoint, "https://example.test/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer fake-test-key")
        self.assertIn('"state": "WAIT_CONFIRM"', content[0]["text"])
        self.assertIn("confirmed, declined, uncertain", content[0]["text"])
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(Judgment.parse(result, "medication").action, "record")

    def test_revoked_permission_prevents_model_retry(self):
        with TemporaryDirectory() as folder:
            settings = Settings.load(ROOT / "config.example.json")
            permission = Event()
            permission.set()

            class InterruptedModel(TimeoutModel):
                def infer(self, observation):
                    permission.clear()
                    raise TimeoutError

            journal = Journal(Path(folder))
            decisions = Decisions(InterruptedModel(), settings, journal)
            decisions.permission = permission
            decisions.assess(Observation("check_in", NOW, "CHECK_IN", "我没事"))
            self.assertEqual(sum(e["event"] == "model_request" for e in records(journal.events)), 1)

    def test_map_text_request_parses_fenced_json_after_think_block(self):
        settings = Settings.load(ROOT / "config.example.json")
        client = MiniCPM("fake-test-key", "https://example.test/v1", "MiniCPM-V-4.7-1B", settings)
        reply = {"conclusion": "responded", "confidence": 0.95, "action": "record", "utterance": "收到。"}
        answer = "<think>非公开内容</think>\n```json\n" + json.dumps(reply) + "\n```"
        envelope = {"id": "chatcmpl-test123", "choices": [{"message": {"content": answer}}]}
        with patch("shenyou.model.https_post", return_value=json.dumps(envelope).encode()) as transport:
            result = client.infer(Observation("check_in", NOW, "CHECK_IN", "我没事"))
        payload = transport.call_args.args[1]
        self.assertIsInstance(payload["messages"][1]["content"], str)
        self.assertIn("responded, uncertain", payload["messages"][1]["content"])
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertFalse(payload["stream"])
        self.assertEqual(result, reply)
        self.assertEqual(client.completion_id, "chatcmpl-test123")

    def test_map_invalid_response_diagnostics_do_not_log_body(self):
        settings = Settings.load(ROOT / "config.example.json")
        cases = [
            (b"private non-JSON body", "non_json_http_body"),
            (b'{"choices":[{"message":{"content":null}}]}', "empty_assistant_content"),
            (b'{"choices":[{"message":{"content":"private assistant text"}}]}', "assistant_content_not_json"),
        ]
        for body, expected in cases:
            with self.subTest(detail=expected), TemporaryDirectory() as folder:
                journal = Journal(Path(folder))
                client = MiniCPM("fake-test-key", "https://example.test/v1", "MiniCPM-V-4.7-1B", settings)
                with patch("shenyou.model.https_post", return_value=body):
                    result = Decisions(client, settings, journal).assess(Observation("check_in", NOW, "CHECK_IN", "我没事"))
                self.assertIsNone(result)
                entries = records(journal.events)
                self.assertIn("api_started_at", entries[0])
                self.assertIn("api_received_at", entries[-1])
                self.assertEqual(entries[-1]["detail"], expected)
                self.assertNotIn("private", journal.events.read_text("utf-8"))
                self.assertNotIn("fake-test-key", journal.events.read_text("utf-8"))

    def test_map_retries_a_response_with_an_unrecognized_conclusion(self):
        settings = Settings.load(ROOT / "config.example.json")
        client = MiniCPM("fake-test-key", "https://example.test/v1", "MiniCPM-V-4.7-1B", settings)
        responses = []
        for conclusion in ("已回应", " Responded "):
            payload = {"conclusion": conclusion, "confidence": 0.95, "action": "record", "utterance": "收到。"}
            responses.append(json.dumps({"choices": [{"message": {"content": json.dumps(payload)}}]}).encode())
        with TemporaryDirectory() as folder:
            journal = Journal(Path(folder))
            with patch("shenyou.model.https_post", side_effect=responses) as transport:
                result = Decisions(client, settings, journal).assess(Observation("check_in", NOW, "CHECK_IN", "我没事"))
            self.assertEqual(transport.call_count, 2)
            self.assertEqual(result.conclusion, "responded")
            self.assertTrue(records(journal.events)[1]["will_retry"])
            self.assertNotIn("已回应", journal.events.read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
