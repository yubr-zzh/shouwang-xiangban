import argparse
from datetime import datetime
import os
from pathlib import Path
import sys

from .agent import Agent
from .config import Settings
from .demo import run_demo
from .journal import Journal
from .journey import load_tours
from .mock import MockCamera, MockMicrophone, MockModel, TerminalDisplay, TerminalSpeaker
from .model import Decisions, MiniCPM
from .ports import Devices
from .journal import FileInbox


ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="安坐家中，神游万里")
    parser.add_argument("command", choices=("demo", "desktop", "clear"))
    parser.add_argument("--config", type=Path, default=ROOT / "config.example.json")
    parser.add_argument("--manifest", type=Path, default=ROOT / "assets/journeys/manifest.json")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--real", action="store_true", help="使用 ModelBest MiniCPM API")
    args = parser.parse_args()
    path = args.data_dir or ROOT / "run" / ("desktop" if args.command != "demo" else
                                          "real-demo" if args.real else "mock-demo")
    journal = Journal(path, echo=args.command == "demo")
    if args.command == "clear":
        if args.data_dir is None:
            parser.error("clear 要求 --data-dir 指定要清除的运行目录")
        journal.clear()
        print(f"已清除事件与模拟家庭收件箱：{path.resolve()}")
        return 0
    try:
        settings = Settings.load(args.config)
        tours = load_tours(args.manifest)
        model = MockModel()
        if args.real:
            key = os.environ.get("MODELBEST_API_KEY")
            if not key:
                parser.error("--real 需要环境变量 MODELBEST_API_KEY")
            model = MiniCPM(
                key, os.environ.get("MODELBEST_BASE_URL", "https://api.modelbest.cn/v1"),
                os.environ.get("MODELBEST_MODEL", "MiniCPM-V-4.7-1B"), settings,
            )
        decisions = Decisions(model, settings, journal)
        if args.command == "demo":
            if args.real:
                print("真实模式只向 MAP 发送合成测试图、脚本文字及任务上下文。")
            devices = Devices(MockCamera(), MockMicrophone(), TerminalDisplay(), TerminalSpeaker(), FileInbox(journal))
            now = datetime.now().astimezone().replace(hour=9, minute=0, second=0, microsecond=0)
            run_demo(Agent(settings, devices, journal, decisions, tours, now), now)
        else:
            from .desktop import run_desktop

            run_desktop(settings, journal, decisions, tours)
    except (OSError, TypeError, ValueError, KeyError, ImportError) as error:
        print(f"启动失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
