from collections import deque
import struct
import zlib

from .model import Observation
from .ports import Frame


def sample_box(*, matches: bool = True) -> Frame:
    """生成无人物、无真实用药信息的模拟台面画面。"""
    width, height = 240, 160
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            color = (235, 228, 210)
            if 32 <= x < 208 and 36 <= y < 124:
                color = (22, 75, 165) if matches else (150, 46, 38)
                if matches and 100 <= x < 140:
                    color = (253, 216, 60)
            rows.extend(color)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
    return Frame(png, "image/png")


class MockCamera:
    def __init__(self, *, frame: Frame | None = None, score: float | None = None):
        self.frame = frame
        self.score = score

    def motion(self) -> float | None:
        return self.score

    def capture(self) -> Frame | None:
        return self.frame

    def stop(self) -> None:
        pass


class MockMicrophone:
    def __init__(self, replies=()):
        self.replies = deque(replies)

    def listen(self) -> str:
        return self.replies.popleft() if self.replies else ""

    def stop(self) -> None:
        self.replies.clear()


class TerminalDisplay:
    def show(self, text, image=None):
        print(f"[屏幕模拟] {text}" + (f" | {image.name}" if image else ""), flush=True)


class TerminalSpeaker:
    def say(self, text, *, slow=False):
        print(f"[{'慢速播报' if slow else '播报'}模拟] {text}", flush=True)

    def music(self, path):
        pass

    def postcard(self, text):
        self.say(text, slow=True)
        return None

    def stop(self):
        pass


class MockModel:
    mode = "mock"
    name = "mock-minicpm"

    def infer(self, observation: Observation) -> dict:
        text = observation.text.rstrip("。！!")
        if observation.task == "medication":
            if text in {"已确认", "我已确认"} or (not text and observation.frame == sample_box()):
                return self.result("confirmed", "record", "已完成确认。")
            return self.result("uncertain", "ask_again", "请再确认。", 0.62)
        if observation.task == "check_in":
            if text in {"我没事", "我很好", "我在"}:
                return self.result("responded", "record", "收到您的回应。")
            return self.result("uncertain", "ask_again", "请再说一次。", 0.60)
        if observation.task == "postcard":
            return self.result("generated", "generate", f"今天体验了{observation.context}，把这段好心情分享给您。")
        if observation.task == "journey":
            return self.result("generated", "generate", observation.context)
        return self.result("generated", "generate", "愿意跟我说说今天最开心的一件事吗？")

    @staticmethod
    def result(conclusion, action, utterance, confidence=0.97):
        return dict(conclusion=conclusion, confidence=confidence, action=action, utterance=utterance)
