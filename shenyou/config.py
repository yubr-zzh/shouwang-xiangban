from dataclasses import dataclass, fields
from datetime import time
import json
from math import isfinite
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    medication_times: list[str]
    summary_time: str
    confirm_seconds: float
    inactive_seconds: float
    check_interval_seconds: float
    check_attempts: int
    motion_threshold: float
    camera_index: int
    motion_poll_seconds: float
    voice_seconds: float
    voice_sample_rate: int
    voice_model_dir: str
    minimum_confidence: float
    model_attempts: int
    model_timeout_seconds: float
    model_max_tokens: int
    retention_days: int
    family_retry_seconds: float
    family_timeout_seconds: float
    journey_stop_seconds: float
    journey_slow_seconds: float
    speech_rate: int
    slow_speech_rate: int
    speech_timeout_seconds: float
    registered_box: str

    @classmethod
    def load(cls, path: Path) -> "Settings":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        settings = cls(**data)
        for field in fields(settings):
            value = getattr(settings, field.name)
            if field.type in (int, float):
                allowed = (int,) if field.type is int else (int, float)
                minimum = 0 if field.name == "camera_index" else 1e-9
                if type(value) not in allowed or not isfinite(value) or value < minimum:
                    raise ValueError(f"配置 {field.name} 的数值无效")
        if not 0 < settings.minimum_confidence <= 1:
            raise ValueError("minimum_confidence 必须在 (0, 1] 内")
        if not isinstance(settings.medication_times, list):
            raise ValueError("medication_times 必须是时刻列表")
        for value in [*settings.medication_times, settings.summary_time]:
            if not isinstance(value, str) or time.fromisoformat(value).strftime("%H:%M") != value:
                raise ValueError("计划时刻必须为 HH:MM")
        for name in ("voice_model_dir", "registered_box"):
            if not isinstance(getattr(settings, name), str):
                raise ValueError(f"配置 {name} 必须为字符串")
        return settings
