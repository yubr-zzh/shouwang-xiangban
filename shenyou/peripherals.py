import base64
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

from .model import https_post
from .ports import Frame


class OpenCVCamera:
    def __init__(self, cv, index: int, permission: Event):
        self.cv = cv
        self.index = index
        self.permission = permission
        self.handle = None
        self.previous = None
        self.unavailable = False
        self.lock = Lock()

    def read(self):
        if not self.permission.is_set() or self.unavailable:
            return None
        if self.handle is None:
            self.handle = self.cv.VideoCapture(self.index)
            if not self.handle.isOpened():
                self.unavailable = True
                self.handle.release()
                self.handle = None
                print("摄像头不可用，活动检测暂停，可使用文字模拟。", flush=True)
                return None
        ok, frame = self.handle.read()
        if not ok:
            self.previous = None
        return frame if ok and self.permission.is_set() else None

    def motion(self) -> float | None:
        with self.lock:
            frame = self.read()
            if frame is None:
                return None
            small = self.cv.resize(frame, (64, 48))
            gray = self.cv.cvtColor(small, self.cv.COLOR_BGR2GRAY)
            previous, self.previous = self.previous, gray
            return float(self.cv.absdiff(previous, gray).mean()) if previous is not None else None

    def capture(self) -> Frame | None:
        with self.lock:
            frame = self.read()
            if frame is None:
                return None
            ok, encoded = self.cv.imencode(".jpg", frame)
            return Frame(encoded.tobytes()) if ok else None

    def stop(self) -> None:
        with self.lock:
            if self.handle is not None:
                self.handle.release()
                self.handle = None
            self.previous = None
            self.unavailable = False


class LocalMicrophone:
    def __init__(self, sd, vosk, settings, permission: Event):
        self.sd = sd
        self.vosk = vosk
        self.settings = settings
        self.permission = permission
        self.cancel = Event()
        self.model = None

    def listen(self) -> str:
        self.cancel.clear()
        if not self.permission.is_set():
            return ""
        try:
            if self.model is None:
                self.model = self.vosk.Model(self.settings.voice_model_dir)
            if self.cancel.is_set() or not self.permission.is_set():
                return ""
            recognizer = self.vosk.KaldiRecognizer(self.model, self.settings.voice_sample_rate)
            audio = bytearray()

            def collect(indata, frames, time_info, status):
                if self.permission.is_set() and not self.cancel.is_set():
                    audio.extend(indata)

            with self.sd.RawInputStream(
                samplerate=self.settings.voice_sample_rate, channels=1, dtype="int16", callback=collect
            ):
                self.cancel.wait(self.settings.voice_seconds)
            if not self.permission.is_set() or self.cancel.is_set():
                return ""
            if not audio:
                return ""
            if recognizer.AcceptWaveform(bytes(audio)):
                result = recognizer.Result()
            else:
                result = recognizer.FinalResult()
            return json.loads(result).get("text", "").replace(" ", "")
        except (OSError, RuntimeError, ValueError) as error:
            print(f"麦克风或本地语音识别不可用（{type(error).__name__}），请使用文字输入。", flush=True)
            return ""

    def stop(self) -> None:
        self.cancel.set()


class DesktopSpeaker:
    def __init__(self, settings, permission: Event, mixer=None):
        self.settings = settings
        self.permission = permission
        self.mixer = mixer
        self.pending = Queue()
        self.lock = Lock()
        self.process = None
        self.worker = Thread(target=self.play, daemon=True)
        self.worker.start()

    def say(self, text: str, *, slow: bool = False) -> None:
        self.pending.put((text, slow))

    def music(self, path: Path | None) -> None:
        if self.mixer is None:
            return
        self.mixer.music.stop()
        if path and path.is_file() and self.permission.is_set():
            try:
                self.mixer.music.load(str(path))
                self.mixer.music.play(-1)
            except (OSError, RuntimeError) as error:
                print(f"背景音频不可用（{type(error).__name__}）。", flush=True)

    def interrupt(self) -> None:
        with self.lock:
            while True:
                try:
                    self.pending.get_nowait()
                except Empty:
                    break
            if self.process and self.process.poll() is None:
                self.process.terminate()

    def stop(self) -> None:
        self.interrupt()
        self.music(None)

    def start(self, *, slow: bool, output: Path | None = None):
        rate = self.settings.slow_speech_rate if slow else self.settings.speech_rate
        command = [sys.executable, "-m", "shenyou.speech", str(rate)]
        if output:
            command.append(str(output))
        return subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def communicate(self, process, text: str) -> bool:
        try:
            process.communicate(input=text.encode(), timeout=self.settings.speech_timeout_seconds)
            return process.returncode == 0
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return False

    def play(self) -> None:
        while True:
            text, slow = self.pending.get()
            try:
                with self.lock:
                    if not self.permission.is_set():
                        continue
                    process = self.start(slow=slow)
                    self.process = process
                if not self.communicate(process, text) and self.permission.is_set():
                    print("语音播报未完成，屏幕仍会显示提示。", flush=True)
            except OSError:
                print("系统语音播报不可用，屏幕仍会显示提示。", flush=True)
            finally:
                with self.lock:
                    self.process = None

    def postcard(self, text: str) -> bytes | None:
        with TemporaryDirectory(prefix="shenyou-speech-") as folder:
            path = Path(folder) / "postcard.wav"
            if not self.permission.is_set():
                raise OSError("采集和发送已暂停")
            try:
                process = self.start(slow=True, output=path)
                if self.communicate(process, text) and path.is_file():
                    audio = path.read_bytes()
                    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
                        return audio
            except OSError:
                pass
        print("语音合成未完成，家庭收件箱将收到旅程摘要。", flush=True)
        return None


class WebhookFamily:
    def __init__(self, url: str, token: str, timeout: float, permission: Event):
        self.url = url
        self.token = token
        self.timeout = timeout
        self.permission = permission

    def send(self, event_id: str, summary: dict, audio: bytes | None = None) -> None:
        if not self.permission.is_set():
            raise OSError("发送已暂停")
        body = {"notification_id": event_id, "summary": summary}
        if audio:
            body["postcard_wav_base64"] = base64.b64encode(audio).decode("ascii")
        headers = {"Idempotency-Key": event_id}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        https_post(self.url, body, self.timeout, headers)
