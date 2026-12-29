from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Frame:
    data: bytes
    mime: str = "image/jpeg"


class Camera(Protocol):
    def motion(self) -> float | None: ...
    def capture(self) -> Frame | None: ...
    def stop(self) -> None: ...


class Microphone(Protocol):
    def listen(self) -> str: ...
    def stop(self) -> None: ...


class Display(Protocol):
    def show(self, text: str, image: Path | None = None) -> None: ...


class Speaker(Protocol):
    def say(self, text: str, *, slow: bool = False) -> None: ...
    def postcard(self, text: str) -> bytes | None: ...
    def music(self, path: Path | None) -> None: ...
    def stop(self) -> None: ...


class FamilyNotifier(Protocol):
    def send(self, event_id: str, summary: dict, audio: bytes | None = None) -> None: ...


@dataclass
class Devices:
    camera: Camera
    microphone: Microphone
    display: Display
    speaker: Speaker
    family: FamilyNotifier
