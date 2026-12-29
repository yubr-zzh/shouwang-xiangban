from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class Stop:
    title: str
    narration: str
    image: Path | None


@dataclass(frozen=True)
class Tour:
    title: str
    aliases: tuple[str, ...]
    stops: tuple[Stop, ...]
    music: Path | None


def load_tours(path: Path) -> dict[str, Tour]:
    def asset(filename: str | None) -> Path | None:
        if not filename:
            return None
        root = path.parent.resolve()
        result = (root / filename).resolve()
        if not result.is_relative_to(root):
            raise ValueError("旅程素材须位于清单目录内")
        return result

    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    tours = {}
    for item in payload["tours"]:
        key = item["id"]
        if key in tours or not item["stops"]:
            raise ValueError("旅程必须有唯一 ID 和至少一站")
        tours[key] = Tour(
            item["title"], tuple(item.get("aliases", [])),
            tuple(Stop(stop["title"], stop["narration"], asset(stop.get("image"))) for stop in item["stops"]),
            asset(item.get("music")),
        )
    return tours
