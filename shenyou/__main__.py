import argparse
from datetime import datetime
from getpass import getpass
import os
from pathlib import Path
import sys

from . import PROJECT_TITLE
from .agent import Agent
from .config import Settings
from .demo import run_demo
from .journal import FileInbox, Journal
from .journey import load_tours
from .mock import MockCamera, MockMicrophone, MockModel, TerminalDisplay, TerminalSpeaker
from .model import Decisions, MiniCPM
from .ports import Devices


ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=f"{PROJECT_TITLE} · 长者守护与陪伴助手")
    parser.add_argument("command", choices=("demo", "desktop", "clear"))
    parser.add_argument("--config", type=Path, default=ROOT / "config.example.json")
    parser.add_argument("--manifest", type=Path, default=ROOT / "assets/journeys/manifest.json")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--real", action="store_true", help="使用 ModelBest MiniCPM API")
    parser.add_argument("--prompt-key", action="store_true", help="从本机终端隐藏输入 MAP API Key")
    args = parser.parse_args()
    if args.prompt_key and (args.command != "demo" or not args.real or not sys.stdin.isatty()):
        parser.error("--prompt-key 需在交互终端中与 demo --real 一起使用")
    now = datetime.now().astimezone()
    path = args.data_dir or ROOT / "run" / "desktop"
    if args.command == "demo" and args.data_dir is None:
        mode = "real" if args.real else "mock"
        path = ROOT / "run" / f"{mode}-demo-{now:%Y%m%d-%H%M%S-%f}"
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
            key = getpass("粘贴 ModelBest API Key（不回显）: ").strip() if args.prompt_key else os.environ.get("MODELBEST_API_KEY")
            if not key:
                parser.error("--real 需要环境变量 MODELBEST_API_KEY 或 --prompt-key")
            model = MiniCPM(
                key, os.environ.get("MODELBEST_BASE_URL", "https://api.modelbest.cn/v1"),
                os.environ.get("MODELBEST_MODEL", "MiniCPM-V-4.7-1B"), settings,
            )
        decisions = Decisions(model, settings, journal)
        if args.command == "demo":
            if args.real:
                print("真实模式只向 MAP 发送合成测试图、脚本文字及任务上下文。")
            devices = Devices(MockCamera(), MockMicrophone(), TerminalDisplay(), TerminalSpeaker(), FileInbox(journal))
            now = now.replace(hour=9, minute=0, second=0, microsecond=0)
            validated = run_demo(Agent(settings, devices, journal, decisions, tours, now), now)
            if not validated:
                print("本轮未同时验证药盒确认和口头回应的模型闭环，日志包含降级或手动确认记录。",
                      file=sys.stderr)
                return 2
        else:
            from .desktop import run_desktop

            run_desktop(settings, journal, decisions, tours)
    except (OSError, TypeError, ValueError, KeyError, ImportError) as error:
        print(f"启动失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
