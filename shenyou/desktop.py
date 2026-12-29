from datetime import datetime
from importlib import import_module
import os
from queue import Empty, Queue
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import messagebox

from . import PROJECT_TITLE
from .agent import Agent, State
from .journal import FileInbox
from .mock import MockCamera, MockMicrophone, TerminalSpeaker
from .peripherals import DesktopSpeaker, LocalMicrophone, OpenCVCamera, WebhookFamily
from .ports import Devices


def optional(name):
    try:
        return import_module(name)
    except (ImportError, OSError):
        return None


class WindowDisplay:
    def __init__(self, messages):
        self.messages = messages

    def show(self, text, image=None):
        self.messages.put((text, image))


def run_desktop(settings, journal, decisions, tours) -> None:
    root = tk.Tk()
    root.title(PROJECT_TITLE)
    root.geometry("880x660")
    root.minsize(720, 500)
    root.configure(bg="#eef3ef")

    commands, messages = Queue(), Queue()
    permission = Event()
    closing = Event()
    is_running = False
    decisions.permission = permission
    notify_url = os.environ.get("SHENYOU_FAMILY_WEBHOOK", "")
    audio_controls = {}
    # 外设在取得同意后由工作线程初始化。
    status = tk.StringVar(value="采集尚未启用")
    visible = tk.StringVar(value="需要本人同意后才能启用采集。")
    canvas = tk.Label(root, bg="#eef3ef")
    tk.Label(root, textvariable=status, font=("Microsoft YaHei", 13), bg="#eef3ef",
             fg="#376353").pack(pady=(18, 4))
    tk.Label(root, textvariable=visible, wraplength=670, justify="center", bg="#eef3ef",
             fg="#18382f", font=("Microsoft YaHei", 23)).pack(padx=18, pady=12)
    canvas.pack(fill="both", expand=True)
    text_entry = tk.Entry(root, font=("Microsoft YaHei", 16))
    text_entry.pack(fill="x", padx=26, pady=6)
    row = tk.Frame(root, bg="#eef3ef")
    row.pack(pady=(4, 12))
    actions = []

    def enqueue(name, value=None):
        if permission.is_set():
            commands.put((name, value))

    def send_text(event=None):
        value = text_entry.get().strip()
        if value:
            enqueue("text", value)
            text_entry.delete(0, tk.END)

    def buttons(enabled):
        for button in actions:
            button.config(state=tk.NORMAL if enabled else tk.DISABLED)
        text_entry.config(state=tk.NORMAL if enabled else tk.DISABLED)

    def toggle():
        nonlocal is_running
        if permission.is_set():
            permission.clear()
            mic = audio_controls.get("mic")
            if mic:
                mic.stop()
            speaker = audio_controls.get("speaker")
            if hasattr(speaker, "interrupt"):
                speaker.interrupt()
            commands.put(("pause", None))
            status.set("正在暂停，摄像头与麦克风将停止采集")
            toggle_button.config(text="恢复采集", state=tk.DISABLED)
            buttons(False)
            return
        cloud = ("本次启用了 MAP：触发时会上传一张图或本地语音转写、时间及任务状态。"
                 if decisions.model.mode == "real" else "本次模型为 Mock，图片及语音转写留在本机。")
        family = ("家庭摘要和主动发送的合成明信片将发到配置的接收端。"
                  if notify_url else "家庭摘要将写入本机模拟收件箱。")
        consent = (
            f"请由使用者本人确认。摄像头会做本地活动检测，麦克风仅在点按后短时收音。\n"
            f"{cloud}\n{family}\n日志保留 {settings.retention_days} 天，可暂停或清除本机记录。\n\n同意启用吗？"
        )
        if not messagebox.askyesno("采集与发送授权", consent, parent=root):
            return
        permission.set()
        if not is_running:
            Thread(target=worker, daemon=True).start()
            is_running = True
        else:
            commands.put(("resume", None))
        buttons(True)
        toggle_button.config(text="暂停采集")
        status.set("采集已启用 · 可随时暂停")

    def clear():
        if not messagebox.askyesno("清除本机事件", "清除事件、待发摘要和模拟家庭收件箱？", parent=root):
            return
        if permission.is_set():
            toggle()
        if is_running:
            commands.put(("clear", None))
        else:
            journal.clear()
            visible.set("本机记录已清除")

    def close():
        if permission.is_set():
            toggle()
        closing.set()
        commands.put(("stop", None))
        root.destroy()

    def handle_messages():
        while True:
            try:
                text, image = messages.get_nowait()
            except Empty:
                break
            visible.set(text)
            if text == "采集已暂停" and not permission.is_set():
                status.set("采集已暂停")
                toggle_button.config(state=tk.NORMAL)
            if text.startswith("采集已暂停，") and not permission.is_set():
                status.set("采集已暂停")
                toggle_button.config(state=tk.NORMAL)
            canvas.configure(image="")
            canvas.image = None
            if image and image.is_file():
                try:
                    from PIL import Image, ImageTk
                    with Image.open(image) as source:
                        source.thumbnail((680, 330))
                        canvas.image = ImageTk.PhotoImage(source.copy())
                    canvas.configure(image=canvas.image)
                except (ImportError, OSError):
                    visible.set(text + "\n（景图无法显示）")
        root.after(80, handle_messages)

    def worker():
        try:
            run_worker()
        except (OSError, RuntimeError, ValueError) as error:
            messages.put((f"桌面外设启动失败（{type(error).__name__}）。请检查依赖和运行目录。", None))
            permission.clear()

    def run_worker():
        cv = optional("cv2")
        sd = optional("sounddevice")
        vosk = optional("vosk") if settings.voice_model_dir else None
        pygame = optional("pygame") if any(tour.music for tour in tours.values()) else None
        mixer = None
        if pygame:
            try:
                pygame.mixer.init()
                mixer = pygame.mixer
            except RuntimeError:
                pass
        camera = OpenCVCamera(cv, settings.camera_index, permission) if cv else MockCamera()
        microphone = LocalMicrophone(sd, vosk, settings, permission) if sd and vosk else MockMicrophone()
        audio_controls["mic"] = microphone
        tts = optional("pyttsx3")
        speaker = DesktopSpeaker(settings, permission, mixer) if tts or mixer else TerminalSpeaker()
        audio_controls["speaker"] = speaker
        if not tts and mixer:
            # 没有系统播报依赖时仍可播放用户提供的旅程背景音。
            speaker.say = TerminalSpeaker().say
            speaker.postcard = TerminalSpeaker().postcard
        family = (
            WebhookFamily(notify_url, os.environ.get("SHENYOU_FAMILY_TOKEN", ""),
                          settings.family_timeout_seconds, permission)
            if notify_url else FileInbox(journal)
        )
        display = WindowDisplay(messages)
        now = datetime.now().astimezone()
        agent = Agent(settings, Devices(camera, microphone, display, speaker, family), journal, decisions, tours, now)
        journal.write(now, "consent_granted", model=decisions.model.mode, external_family=bool(notify_url))
        missing = []
        if not cv:
            missing.append("摄像头模拟")
        if not sd or not vosk:
            missing.append("请用文字输入")
        if not tts:
            missing.append("屏幕提示代替语音")
        display.show("我是桌面 AI 伙伴。" + ("\n" + " · ".join(missing) if missing else ""))
        next_motion = 0.0
        try:
            while not closing.is_set():
                try:
                    name, value = commands.get(timeout=0.12)
                except Empty:
                    name, value = "", None
                now = datetime.now().astimezone()
                if name == "stop":
                    break
                if name == "pause":
                    agent.pause(now)
                elif name == "resume" and permission.is_set():
                    agent.resume(now)
                elif name == "clear":
                    agent.clear(now)
                elif permission.is_set() and not agent.paused:
                    if name == "text":
                        if hasattr(speaker, "interrupt"):
                            speaker.interrupt()
                        agent.input(now, value)
                    elif name == "camera":
                        agent.confirm(now, image=True)
                    elif name == "listen":
                        if hasattr(speaker, "interrupt"):
                            speaker.interrupt()
                        if sd and vosk:
                            display.show("正在短时收音，请说话。")
                            agent.listen(now)
                        else:
                            display.show("语音设备未配置，请在输入框输入。")
                    elif name == "ok" and agent.state == State.CHECK_IN:
                        agent.resolve_check(now, "manual_button")
                        display.show("已收到回应。")
                    elif name == "remind":
                        agent.remind(now)
                    elif name == "next":
                        if agent.tour:
                            if hasattr(speaker, "interrupt"):
                                speaker.interrupt()
                            agent.next_stop(now)
                    elif name == "finish":
                        if hasattr(speaker, "interrupt"):
                            speaker.interrupt()
                        agent.finish_tour(now)
                    elif name == "postcard":
                        agent.send_postcard(now)
                    now = datetime.now().astimezone()
                    if permission.is_set():
                        if monotonic() >= next_motion:
                            agent.observe_motion(now)
                            next_motion = monotonic() + settings.motion_poll_seconds
                        agent.tick(now)
        except (OSError, ValueError) as error:
            display.show(f"工作线程异常（{type(error).__name__}）。请关闭窗口并检查运行目录和设备。")
            permission.clear()
        finally:
            permission.clear()
            microphone.stop()
            camera.stop()
            speaker.stop()

    text_entry.bind("<Return>", send_text)
    for label, callback in (
        ("发送文字", send_text), ("说话", lambda: enqueue("listen")),
        ("展示药盒", lambda: enqueue("camera")), ("我没事", lambda: enqueue("ok")),
        ("试播提醒", lambda: enqueue("remind")), ("下一站", lambda: enqueue("next")),
        ("结束云游", lambda: enqueue("finish")), ("发送明信片", lambda: enqueue("postcard")),
    ):
        button = tk.Button(row, text=label, command=callback)
        button.pack(side="left", padx=3)
        actions.append(button)
    controls = tk.Frame(root, bg="#eef3ef")
    controls.pack(pady=(0, 12))
    toggle_button = tk.Button(controls, text="启用采集", command=toggle, width=15)
    toggle_button.pack(side="left", padx=8)
    tk.Button(controls, text="清除本机记录", command=clear, width=15).pack(side="left", padx=8)
    root.protocol("WM_DELETE_WINDOW", close)
    buttons(False)
    root.after(80, handle_messages)
    root.mainloop()
