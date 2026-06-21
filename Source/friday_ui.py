from __future__ import annotations

import argparse
import math
import queue
import shutil
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import scrolledtext, ttk

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

try:
    import speech_recognition as sr
except ImportError:  # pragma: no cover
    sr = None  # type: ignore

from friday_runtime import build_friday_agent
from friday_tts import PiperTTS

try:
    from friday_stt import PushToTalkSTT
except ImportError:  # pragma: no cover
    PushToTalkSTT = None  # type: ignore


BG = "#00070b"
PANEL = "#031019"
PANEL_2 = "#061824"
CYAN = "#00f6ff"
CYAN_SOFT = "#52fbff"
CYAN_DIM = "#0a6f78"
BLUE = "#1b7dff"
MAGENTA = "#ff4df3"
TEXT = "#d8fbff"
MUTED = "#77a9b1"
WARN = "#ffd166"


@dataclass(frozen=True)
class UiEvent:
    kind: str
    value: object = None


class FridayHUD:
    def __init__(self, live_local: bool = False, voice: bool = True, wake_word: str = "friday") -> None:
        self.root = tk.Tk()
        self.root.title("FRIDAY")
        self.root.geometry("1260x780")
        self.root.minsize(1040, 660)
        self.root.configure(bg=BG)

        self.agent = build_friday_agent(dry_run=not live_local)
        self.tts = PiperTTS()
        self.stt = PushToTalkSTT() if PushToTalkSTT is not None else None

        self.wake_word = wake_word.strip().lower() or "friday"
        self.voice_enabled = tk.BooleanVar(value=voice)
        self.listening_enabled = tk.BooleanVar(value=False)
        self.debug_enabled = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="AWAITING WAKE WORD")
        self._net_last = psutil.net_io_counters() if psutil else None
        self.route_status = tk.StringVar(value="ROUTE: IDLE")
        self.last_heard = tk.StringVar(value="Say the wake word to begin.")
        self.last_answer = tk.StringVar(value="FRIDAY is online and listening for the wake word.")
        self.event_queue: queue.Queue[UiEvent] = queue.Queue()
        self.history: list[str] = []
        self._pulse = 0.0
        self._system_ticks = 0
        self._net_last = psutil.net_io_counters() if psutil else None
        self._net_last_time = time.time()
        self._listener_thread: threading.Thread | None = None
        self._stop = threading.Event()

        self._configure_style()
        self._build_ui(live_local=live_local)
        self._tick_system()
        self._animate_core()
        self._drain_events()

    def run(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.mainloop()

    def _configure_style(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Friday.Horizontal.TProgressbar",
            troughcolor="#021018",
            background=CYAN,
            bordercolor=CYAN_DIM,
            lightcolor=CYAN,
            darkcolor=CYAN_DIM,
            thickness=8,
        )
        style.configure("Friday.TCheckbutton", background=PANEL, foreground=TEXT, font=("Consolas", 10))

    def _build_ui(self, live_local: bool) -> None:
        self.root.grid_columnconfigure(0, minsize=300)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_columnconfigure(2, minsize=320)
        self.root.grid_rowconfigure(1, weight=1)

        header = tk.Frame(self.root, bg=BG)
        header.grid(row=0, column=0, columnspan=3, sticky="ew", padx=18, pady=(14, 6))
        header.grid_columnconfigure(1, weight=1)
        tk.Label(header, text="FRIDAY  ▸", fg=CYAN, bg=BG, font=("Consolas", 30, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(header, textvariable=self.status, fg=CYAN_SOFT, bg=BG, font=("Consolas", 14, "bold")).grid(row=0, column=1, sticky="w", padx=18)
        mode = "LIVE LOCAL" if live_local else "DRY RUN"
        tk.Label(header, text=mode, fg=WARN if live_local else CYAN_DIM, bg=BG, font=("Consolas", 12, "bold")).grid(row=0, column=2, sticky="e")

        self.left = self._panel(self.root)
        self.left.grid(row=1, column=0, sticky="nsew", padx=(18, 8), pady=8)
        self._build_component_panel(self.left)

        center = tk.Frame(self.root, bg=BG)
        center.grid(row=1, column=1, sticky="nsew", padx=8, pady=8)
        center.grid_columnconfigure(0, weight=1)
        center.grid_rowconfigure(0, weight=1)
        center.grid_rowconfigure(1, weight=0)

        self.core = tk.Canvas(center, bg=BG, highlightthickness=0)
        self.core.grid(row=0, column=0, sticky="nsew")

        self.answer_panel = self._panel(center)
        self.answer_panel.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.answer_panel.grid_columnconfigure(0, weight=1)
        tk.Label(self.answer_panel, text="VOICE CONTROL", fg=CYAN, bg=PANEL, font=("Consolas", 14, "bold")).grid(row=0, column=0, sticky="w", padx=20, pady=(12, 4))
        self.heard_label = tk.Label(self.answer_panel, textvariable=self.last_heard, fg=CYAN_SOFT, bg=PANEL, font=("Consolas", 12), anchor="w")
        self.heard_label.grid(row=1, column=0, sticky="ew", padx=20)
        self.answer_label = tk.Label(self.answer_panel, textvariable=self.last_answer, fg=TEXT, bg=PANEL, font=("Consolas", 12), wraplength=620, justify="left", anchor="w")
        self.answer_label.grid(row=2, column=0, sticky="ew", padx=20, pady=(8, 14))

        self.control_bar = tk.Frame(center, bg=BG)
        self.control_bar.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.control_bar.grid_columnconfigure(0, weight=1)
        self._button(self.control_bar, "WAKE WORD: " + self.wake_word.upper(), lambda: None).grid(row=0, column=0, padx=(0, 8), sticky="ew")
        self._button(self.control_bar, "TOGGLE MIC", self._toggle_listen).grid(row=0, column=1)

        self.right = self._panel(self.root)
        self.right.grid(row=1, column=2, sticky="nsew", padx=(8, 18), pady=8)
        self._build_right_panel(self.right)

    def _build_component_panel(self, parent: tk.Frame) -> None:
        self._section(parent, "COMPONENT LOAD")
        self.cpu_meter = self._holo_meter(parent, "CPU")
        self.ram_meter = self._holo_meter(parent, "MEMORY")
        self.disk_meter = self._holo_meter(parent, "STORAGE")
        self.battery_meter = self._holo_meter(parent, "POWER")
        self.net_label = self._line(parent, "NET 0 KB/s")
        self.core_count = self._line(parent, "")
        self.boot_label = self._line(parent, "")

        self._section(parent, "PROCESS SCAN")
        self.proc_label = tk.Label(parent, text="", fg=MUTED, bg=PANEL, justify="left", font=("Consolas", 9))
        self.proc_label.pack(anchor="w", fill="x", padx=16, pady=(4, 12))

    def _build_right_panel(self, parent: tk.Frame) -> None:
        self._section(parent, "OPERATIONS")
        tk.Label(parent, textvariable=self.route_status, fg=TEXT, bg=PANEL, font=("Consolas", 10, "bold")).pack(anchor="w", padx=16, pady=(0, 8))
        ttk.Checkbutton(parent, text="Speak replies", variable=self.voice_enabled, style="Friday.TCheckbutton").pack(anchor="w", padx=16, pady=4)
        ttk.Checkbutton(parent, text="Debug overlay", variable=self.debug_enabled, style="Friday.TCheckbutton").pack(anchor="w", padx=16, pady=4)
        self._button(parent, "START / STOP LISTENING", self._toggle_listen).pack(fill="x", padx=16, pady=12)

        self._section(parent, "EVIDENCE")
        self.evidence = scrolledtext.ScrolledText(parent, height=12, bg="#02090d", fg=MUTED, relief="flat", font=("Consolas", 9), wrap="word")
        self.evidence.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.evidence.configure(state="disabled")

        self._section(parent, "RECENT EXCHANGE")
        self.history_box = scrolledtext.ScrolledText(parent, height=8, bg="#02090d", fg="#7ddee8", relief="flat", font=("Consolas", 9), wrap="word")
        self.history_box.pack(fill="x", padx=16, pady=(0, 16))
        self.history_box.configure(state="disabled")

    def _panel(self, parent: tk.Misc) -> tk.Frame:
        return tk.Frame(parent, bg=PANEL, highlightbackground="#07323a", highlightthickness=1, padx=2, pady=2)

    def _section(self, parent: tk.Frame, text: str) -> None:
        tk.Label(parent, text=text, fg=CYAN, bg=PANEL, font=("Consolas", 13, "bold")).pack(anchor="w", padx=16, pady=(16, 8))

    def _line(self, parent: tk.Frame, text: str) -> tk.Label:
        label = tk.Label(parent, text=text, fg=MUTED, bg=PANEL, justify="left", font=("Consolas", 10))
        label.pack(anchor="w", padx=16, pady=4)
        return label

    def _button(self, parent: tk.Misc, text: str, command) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg="#041f2a",
            fg=CYAN,
            activebackground="#083540",
            activeforeground=TEXT,
            relief="flat",
            font=("Consolas", 10, "bold"),
            padx=12,
            pady=9,
        )

    def _holo_meter(self, parent: tk.Frame, label: str) -> tuple[ttk.Progressbar, tk.Label]:
        frame = tk.Frame(parent, bg=PANEL)
        frame.pack(fill="x", padx=16, pady=8)
        top = tk.Frame(frame, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text=label, fg=TEXT, bg=PANEL, font=("Consolas", 10, "bold")).pack(side="left")
        value = tk.Label(top, text="0%", fg=CYAN_SOFT, bg=PANEL, font=("Consolas", 10))
        value.pack(side="right")
        bar = ttk.Progressbar(frame, maximum=100, style="Friday.Horizontal.TProgressbar")
        bar.pack(fill="x", pady=(5, 0))
        return bar, value

    def _send_text(self) -> None:
        return

    def _handle_user_text(self, text: str) -> None:
        stripped = text.strip()
        if not stripped:
            self.event_queue.put(UiEvent("status", "AWAITING WAKE WORD"))
            return
        self.last_heard.set(f"YOU: {stripped}")
        self._push_history(f"YOU: {stripped}")
        self.status.set("THINKING")
        threading.Thread(target=self._agent_worker, args=(stripped,), daemon=True).start()

    def _agent_worker(self, text: str) -> None:
        try:
            response = self.agent.handle(text)
            self.event_queue.put(UiEvent("response", response))
        except Exception as error:
            self.event_queue.put(UiEvent("error", str(error)))

    def _toggle_listen(self) -> None:
        if self.stt is None or sr is None:
            self.last_answer.set(
                "Speech input is unavailable. Install speech_recognition and the local STT dependencies to enable listening."
            )
            return

        enabled = not self.listening_enabled.get()
        self.listening_enabled.set(enabled)
        if enabled:
            self.status.set("LISTENING FOR WAKE WORD")
            self.last_answer.set(f"Say '{self.wake_word}' to activate FRIDAY.")
            self._stop.clear()
            self._listener_thread = threading.Thread(target=self._listen_loop, daemon=True)
            self._listener_thread.start()
        else:
            self.status.set("AWAITING WAKE WORD")
            self._stop.set()

    def _listen_loop(self) -> None:
        if sr is None or self.stt is None:
            return

        while self.listening_enabled.get() and not self._stop.is_set():
            try:
                self.event_queue.put(UiEvent("status", "LISTENING FOR WAKE WORD"))
                text = self.stt.listen_for_phrase().strip()
                if not text:
                    continue

                lower_text = text.lower()
                if self.wake_word in lower_text:
                    cleaned = lower_text.replace(self.wake_word, "", 1).strip()
                    if not cleaned:
                        self.event_queue.put(UiEvent("heard", f"{self.wake_word} detected, awaiting command."))
                        continue
                    self.event_queue.put(UiEvent("heard", cleaned))
                else:
                    self.event_queue.put(UiEvent("status", "AWAITING WAKE WORD"))
            except sr.WaitTimeoutError:
                continue
            except Exception as error:
                self.event_queue.put(UiEvent("error", f"Speech input error: {error}"))
                time.sleep(1)

    def _drain_events(self) -> None:
        while True:
            try:
                event = self.event_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_event(event)
        self.root.after(90, self._drain_events)

    def _handle_event(self, event: UiEvent) -> None:
        if event.kind == "status":
            self.status.set(str(event.value))
        elif event.kind == "heard":
            self._handle_user_text(str(event.value))
        elif event.kind == "response":
            response = event.value
            visible = self._visible_answer(response.message)
            self.route_status.set(f"ROUTE: {response.decision.route.value.upper()}")
            self.last_answer.set(visible)
            self._push_history(f"FRIDAY: {visible}")
            self._set_evidence(response.message)
            if self.debug_enabled.get():
                self._push_history(f"DEBUG: {response.decision.reason} | {response.decision.canonical_text}")
            if self.voice_enabled.get():
                self.status.set("SPEAKING")
                threading.Thread(target=self._speak_worker, args=(response.message,), daemon=True).start()
            else:
                self.status.set("AWAITING WAKE WORD" if self.listening_enabled.get() else "ONLINE")
        elif event.kind == "spoken":
            self.status.set("AWAITING WAKE WORD" if self.listening_enabled.get() else "ONLINE")
        elif event.kind == "error":
            self.last_answer.set(str(event.value))
            self._push_history(f"ERROR: {event.value}")
            self.status.set("LISTENING" if self.listening_enabled.get() else "ONLINE")

    def _speak_worker(self, text: str) -> None:
        self.tts.speak(text)
        self.event_queue.put(UiEvent("spoken"))

    def _push_history(self, text: str) -> None:
        self.history.append(text)
        self.history = self.history[-8:]
        self.history_box.configure(state="normal")
        self.history_box.delete("1.0", "end")
        self.history_box.insert("end", "\n\n".join(self.history))
        self.history_box.configure(state="disabled")

    def _set_evidence(self, message: str) -> None:
        evidence = self._extract_evidence(message)
        self.evidence.configure(state="normal")
        self.evidence.delete("1.0", "end")
        self.evidence.insert("end", evidence or "No evidence attached.")
        self.evidence.configure(state="disabled")

    @staticmethod
    def _visible_answer(message: str) -> str:
        marker = "\nSources:"
        if marker in message:
            return message.split(marker, 1)[0].strip()
        return message.strip()

    @staticmethod
    def _extract_evidence(message: str) -> str:
        marker = "Sources:"
        if marker not in message:
            return ""
        return message.split(marker, 1)[1].strip()

    def _tick_system(self) -> None:
        if psutil is None:
            self._set_meter(self.cpu_meter, 0)
            self._set_meter(self.ram_meter, 0)
            self._set_meter(self.disk_meter, 0)
            self._set_meter(self.battery_meter, 100)
            self.net_label.configure(text="NET DOWN N/A   UP N/A")
            self.core_count.configure(text="CORES N/A")
            self.boot_label.configure(text="UPTIME N/A")
            self.proc_label.configure(text="Process metrics unavailable.")
            self.root.after(1000, self._tick_system)
            return

        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory().percent
        root_drive = Path.home().anchor or "C:\\"
        disk = shutil.disk_usage(root_drive)
        disk_percent = (disk.used / disk.total) * 100
        battery = psutil.sensors_battery()
        battery_percent = battery.percent if battery else 100

        self._set_meter(self.cpu_meter, cpu)
        self._set_meter(self.ram_meter, ram)
        self._set_meter(self.disk_meter, disk_percent)
        self._set_meter(self.battery_meter, battery_percent)

        net = psutil.net_io_counters()
        now = time.time()
        if self._net_last is None:
            self._net_last = net
            self._net_last_time = now
        elapsed = max(now - self._net_last_time, 0.1)
        down = (net.bytes_recv - self._net_last.bytes_recv) / elapsed / 1024
        up = (net.bytes_sent - self._net_last.bytes_sent) / elapsed / 1024
        self._net_last = net
        self._net_last_time = now
        self.net_label.configure(text=f"NET DOWN {down:6.1f} KB/s   UP {up:6.1f} KB/s")
        self.core_count.configure(text=f"CORES {psutil.cpu_count(logical=True)} logical   THREADS active")
        self.boot_label.configure(text=f"UPTIME {self._uptime_text()}")

        self._system_ticks += 1
        if self._system_ticks % 4 == 1:
            top = sorted(
                psutil.process_iter(["name", "memory_percent"]),
                key=lambda p: p.info.get("memory_percent") or 0,
                reverse=True,
            )[:6]
            lines = []
            for proc in top:
                lines.append(f"{proc.info.get('name', '?')[:20]:20} {proc.info.get('memory_percent', 0):4.1f}%")
            self.proc_label.configure(text="\n".join(lines))
        self.root.after(1000, self._tick_system)

    @staticmethod
    def _set_meter(meter: tuple[ttk.Progressbar, tk.Label], value: float) -> None:
        bar, label = meter
        value = max(0, min(100, value))
        bar["value"] = value
        label.configure(text=f"{value:4.1f}%")

    @staticmethod
    def _uptime_text() -> str:
        seconds = int(time.time() - psutil.boot_time())
        hours, remainder = divmod(seconds, 3600)
        minutes, _ = divmod(remainder, 60)
        return f"{hours}h {minutes}m"

    def _animate_core(self) -> None:
        self.core.delete("all")
        width = max(self.core.winfo_width(), 720)
        height = max(self.core.winfo_height(), 430)
        cx = width // 2
        cy = height // 2 - 18
        self._pulse = (self._pulse + 2.2) % 360

        self._draw_soft_background(width, height)

        status = self.status.get()
        glow = CYAN if status in {"ONLINE", "LISTENING"} else WARN if status == "THINKING" else MAGENTA

        self._draw_wavy_core(cx, cy, glow)
        self._draw_float_modules(cx, cy, width)
        self.root.after(80, self._animate_core)

    def _draw_soft_background(self, width: int, height: int) -> None:
        for y in range(0, height, 48):
            self.core.create_line(0, y, width, y, fill="#021018")
        for x in range(0, width, 72):
            self.core.create_line(x, 0, x, height, fill="#020d14")
        band_y = int((self._pulse * 1.3) % max(height, 1))
        self.core.create_rectangle(0, band_y, width, band_y + 10, fill="#031a22", outline="")

    def _draw_wavy_core(self, cx: int, cy: int, glow: str) -> None:
        t = math.radians(self._pulse)
        for layer in range(7):
            radius = 62 + layer * 16
            points = []
            steps = 84
            for i in range(steps):
                angle = (math.pi * 2 * i) / steps
                wave = math.sin(angle * 5 + t * (1.4 + layer * 0.08)) * (8 + layer)
                wave += math.cos(angle * 3 - t * 0.9) * 5
                r = radius + wave
                points.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
            color = glow if layer in {0, 3} else CYAN_DIM if layer < 5 else "#043945"
            width = 2 if layer in {0, 3} else 1
            for i in range(0, len(points), 2):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % len(points)]
                self.core.create_line(x1, y1, x2, y2, fill=color, width=width)

        for radius, color in ((210, "#04313a"), (176, "#06545e"), (124, "#098c9a")):
            self.core.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, outline=color, width=1)

        for offset, radius, extent in ((0, 218, 52), (130, 185, 70), (260, 148, 46)):
            self.core.create_arc(
                cx - radius,
                cy - radius,
                cx + radius,
                cy + radius,
                start=self._pulse + offset,
                extent=extent,
                outline=glow,
                width=3,
                style="arc",
            )

        self.core.create_oval(cx - 44, cy - 44, cx + 44, cy + 44, fill="#021019", outline=glow, width=2)
        self.core.create_text(cx, cy - 9, text="FRIDAY", fill=glow, font=("Consolas", 28, "bold"))
        self.core.create_text(cx, cy + 27, text=self.status.get(), fill=TEXT, font=("Consolas", 12))

    def _draw_float_modules(self, cx: int, cy: int, width: int) -> None:
        left_x = max(28, cx - 360)
        right_x = min(width - 230, cx + 230)
        modules = [
            (left_x, cy - 145, "AUDIO", "MIC ARMED" if self.listening_enabled.get() else "STANDBY"),
            (left_x + 30, cy + 116, "MODEL", self.route_status.get().replace("ROUTE: ", "")),
            (right_x, cy - 126, "VOICE", "PIPER READY"),
            (right_x - 25, cy + 104, "CACHE", "AUTO CLEAN"),
        ]
        for x, y, title, value in modules:
            self.core.create_rectangle(x, y, x + 172, y + 54, outline="#074d56", fill="#020b10", width=1)
            self.core.create_line(x, y + 54, x + 38, y + 72, fill="#074d56")
            self.core.create_text(x + 12, y + 14, text=title, anchor="w", fill=CYAN, font=("Consolas", 9, "bold"))
            self.core.create_text(x + 12, y + 36, text=value[:22], anchor="w", fill=TEXT, font=("Consolas", 9))

    def _close(self) -> None:
        self._stop.set()
        self.root.destroy()


def main() -> None:
    from friday_hud import main as hud_main

    parser = argparse.ArgumentParser(description="Run the FRIDAY browser HUD.")
    parser.add_argument("--live-local", action="store_true", help="Allow local PC actions.")
    parser.add_argument("--no-voice", action="store_true", help="Do not speak replies.")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--browser", default="chrome", help="Browser to open the HUD in (chrome or default).")
    parser.add_argument("--no-open", action="store_true", help="Do not open the browser automatically.")
    args = parser.parse_args()

    hud_main(
        live_local=args.live_local,
        no_voice=args.no_voice,
        host=args.host,
        port=args.port,
        browser=args.browser,
        no_open=args.no_open,
    )


if __name__ == "__main__":
    main()
