"""在可中断的子进程中调用电脑已安装的语音引擎。"""

import sys


def main() -> None:
    import pyttsx3

    engine = pyttsx3.init()
    engine.setProperty("rate", int(sys.argv[1]))
    # 优先选择系统已安装的中文音色。
    for voice in engine.getProperty("voices"):
        label = f"{voice.id} {voice.name} {voice.languages}".lower()
        if any(marker in label for marker in ("zh-", "zh_", "chinese", "huihui", "yaoyao", "xiaoxiao")):
            engine.setProperty("voice", voice.id)
            break
    text = sys.stdin.buffer.read().decode()
    if len(sys.argv) > 2:
        engine.save_to_file(text, sys.argv[2])
    else:
        engine.say(text)
    engine.runAndWait()


if __name__ == "__main__":
    main()
