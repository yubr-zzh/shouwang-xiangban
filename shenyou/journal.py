from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from uuid import uuid4


def json_line(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def append_line(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        if file.tell():
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":
                file.seek(0)
                content = file.read()
                file.truncate(content.rfind(b"\n") + 1)
        file.write((json_line(record) + "\n").encode())
        file.flush()
        os.fsync(file.fileno())


def records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    content = path.read_bytes()
    # 进程意外中断时，忽略没有完整换行的末尾半条记录。
    return [json.loads(line) for line in content.split(b"\n")[:-1] if line.strip()]


class Journal:
    def __init__(self, root: Path, *, echo: bool = False):
        self.root = root
        self.events = root / "events.jsonl"
        self.inbox = root / "family-inbox.jsonl"
        self.postcards = root / "postcards"
        self.echo = echo

    def write(self, now: datetime, event: str, **fields) -> dict:
        record = {"time": now.isoformat(), "event": event, **fields}
        append_line(self.events, record)
        if self.echo:
            print(json_line(record), flush=True)
        return record

    def enqueue(self, now: datetime, summary: dict) -> None:
        self.write(now, "family_queued", notification_id=uuid4().hex, summary=summary)

    def pending(self) -> list[dict]:
        history = records(self.events)
        sent = {entry["notification_id"] for entry in history if entry["event"] == "family_sent"}
        return [
            entry for entry in history
            if entry["event"] == "family_queued" and entry["notification_id"] not in sent
        ]

    def prune(self, now: datetime, days: int) -> None:
        cutoff = now - timedelta(days=days)
        for path in (self.events, self.inbox):
            if not path.exists():
                continue
            temporary = path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8", newline="\n") as file:
                for entry in records(path):
                    if datetime.fromisoformat(entry["time"]) >= cutoff:
                        file.write(json_line(entry) + "\n")
            temporary.replace(path)
        preserved = {entry.get("postcard_file") for entry in records(self.inbox)}
        for path in self.postcards.glob("*.wav"):
            if path.name not in preserved:
                path.unlink(missing_ok=True)

    def clear(self) -> None:
        for path in (self.events, self.inbox):
            path.unlink(missing_ok=True)
            path.with_suffix(".tmp").unlink(missing_ok=True)
        for path in self.postcards.glob("*.wav"):
            path.unlink(missing_ok=True)


class FileInbox:
    def __init__(self, journal: Journal):
        self.path = journal.inbox
        self.postcards = journal.postcards

    def send(self, event_id: str, summary: dict, audio: bytes | None = None) -> None:
        if any(entry["notification_id"] == event_id for entry in records(self.path)):
            return
        filename = None
        if audio and summary["kind"] == "postcard":
            self.postcards.mkdir(parents=True, exist_ok=True)
            filename = f"{event_id}.wav"
            (self.postcards / filename).write_bytes(audio)
        append_line(self.path, {
            "time": datetime.now().astimezone().isoformat(),
            "notification_id": event_id,
            "summary": summary,
            "postcard_file": filename,
            "audio_unavailable": summary["kind"] == "postcard" and filename is None,
        })
