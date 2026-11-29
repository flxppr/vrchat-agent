"""The control menu: a desktop window for driving the agent.

    vrchat-agent-menu            (or the packaged vrchat-agent.exe)

Moves, turns, the chatbox, the voice and the voice loop, Stop and Panic,
and a live transcript. Built on Tkinter, which ships with Python, so the
packaged .exe needs nothing else installed.
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import ttk

from .app import VOICES, AgentApp

PAD = 8
COLORS = {
    "heard": "#2f5d8a", "said": "#2e6b45", "move": "#7a5a1e", "info": "#5f5b55", "warn": "#b3261e",
}


class Menu:
    def __init__(self, root: tk.Tk, app: AgentApp | None = None):
        self.root = root
        self.events: queue.Queue = queue.Queue()
        self.app = app or AgentApp(self._on_event)
        if app is not None:
            app.on_event = self._on_event
        self.state: dict = {}
        self._closing = False

        root.title("vrchat-agent")
        root.minsize(860, 600)
        try:
            from pathlib import Path
            root.iconbitmap(str(Path(__file__).with_name("web") / "icon.ico"))
        except tk.TclError:
            pass
        self._style()
        self._build()
        self.app.start()
        threading.Thread(target=self._poll_status, name="status", daemon=True).start()
        root.after(100, self._drain)
        root.after(300, self._show_status)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda e: self.app.stop())

    # -- look

    def _style(self) -> None:
        s = ttk.Style(self.root)
        if "vista" in s.theme_names():
            s.theme_use("vista")
        s.configure("Title.TLabel", font=("Segoe UI Semibold", 13))
        s.configure("Key.TLabel", foreground="#6d6a64")
        s.configure("Value.TLabel", font=("Segoe UI Semibold", 10))
        s.configure("TLabelframe.Label", font=("Segoe UI Semibold", 10))

    def _build(self) -> None:
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)

        # header: status and the two big buttons
        head = ttk.Frame(root, padding=(PAD * 2, PAD * 2, PAD * 2, PAD))
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="vrchat-agent", style="Title.TLabel").grid(row=0, column=0, sticky="w")
        stat = ttk.Frame(head)
        stat.grid(row=0, column=1, sticky="w", padx=(PAD * 3, 0))
        self.status_vars = {}
        for i, (key, label) in enumerate([("vrchat", "VRChat"), ("loop", "Voice loop"),
                                          ("mic", "Mic"), ("moving", "Moving")]):
            ttk.Label(stat, text=label, style="Key.TLabel").grid(row=0, column=i, sticky="w", padx=(0, PAD * 3))
            var = tk.StringVar(value="...")
            ttk.Label(stat, textvariable=var, style="Value.TLabel").grid(row=1, column=i, sticky="w",
                                                                       padx=(0, PAD * 3))
            self.status_vars[key] = var
        btns = ttk.Frame(head)
        btns.grid(row=0, column=2, sticky="e")
        tk.Button(btns, text="Stop", width=8, font=("Segoe UI Semibold", 11), relief="groove",
                  command=self.app.stop).pack(side="left", padx=(0, PAD))
        tk.Button(btns, text="PANIC", width=9, font=("Segoe UI Semibold", 11), bg="#b3261e", fg="white",
                  activebackground="#8f1d16", activeforeground="white", relief="flat",
                  command=self.app.panic).pack(side="left")

        # controls
        body = ttk.Frame(root, padding=(PAD * 2, 0, PAD * 2, PAD))
        body.grid(row=1, column=0, sticky="ew")
        for c in range(3):
            body.columnconfigure(c, weight=1, uniform="col")
        self._move_box(body).grid(row=0, column=0, sticky="nsew", padx=(0, PAD))
        self._voice_box(body).grid(row=0, column=1, sticky="nsew", padx=(0, PAD))
        self._chat_box(body).grid(row=0, column=2, sticky="nsew")

        # transcript
        log = ttk.LabelFrame(root, text="Transcript", padding=PAD)
        log.grid(row=2, column=0, sticky="nsew", padx=PAD * 2, pady=(0, PAD))
        log.columnconfigure(0, weight=1)
        log.rowconfigure(0, weight=1)
        self.text = tk.Text(log, wrap="word", height=12, state="disabled", relief="flat",
                            font=("Segoe UI", 10), padx=6, pady=4, background="#fbfaf8")
        sb = ttk.Scrollbar(log, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.text.tag_configure("time", foreground="#9b978f")
        for kind, color in COLORS.items():
            self.text.tag_configure(kind, foreground=color, font=("Segoe UI Semibold", 10))

        foot = ttk.Frame(root, padding=(PAD * 2, 0, PAD * 2, PAD * 2))
        foot.grid(row=3, column=0, sticky="ew")
        self.foot_var = tk.StringVar(value="")
        ttk.Label(foot, textvariable=self.foot_var, style="Key.TLabel").pack(side="left")

    def _move_box(self, parent) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text="Move", padding=PAD)
        top = ttk.Frame(box)
        top.pack(fill="x")
        ttk.Label(top, text="Distance (m)").pack(side="left")
        self.dist = tk.DoubleVar(value=2.0)
        ttk.Spinbox(top, from_=0.5, to=20, increment=0.5, width=5, textvariable=self.dist).pack(side="left", padx=PAD)
        self.run_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Run", variable=self.run_var).pack(side="left")

        pad = ttk.Frame(box)
        pad.pack(pady=(PAD, 0))
        b = dict(width=9)
        ttk.Button(pad, text="Forward", command=lambda: self._go("go"), **b).grid(row=0, column=1, pady=2)
        ttk.Button(pad, text="Left", command=lambda: self._go("left"), **b).grid(row=1, column=0, padx=2)
        ttk.Button(pad, text="Jump", command=lambda: self.app.command("jump"), **b).grid(row=1, column=1)
        ttk.Button(pad, text="Right", command=lambda: self._go("right"), **b).grid(row=1, column=2, padx=2)
        ttk.Button(pad, text="Back", command=lambda: self._go("back"), **b).grid(row=2, column=1, pady=2)

        turns = ttk.Frame(box)
        turns.pack(pady=(PAD, 0))
        ttk.Label(turns, text="Turn").grid(row=0, column=0, padx=(0, PAD))
        for i, deg in enumerate((-90, -45, 45, 90, 180)):
            label = f"{abs(deg)}° {'left' if deg < 0 else 'right'}" if deg != 180 else "180°"
            ttk.Button(turns, text=label, width=8, command=lambda d=deg: self.app.command(f"turn {d}")
                       ).grid(row=0, column=i + 1, padx=1)

        cmd = ttk.Frame(box)
        cmd.pack(fill="x", pady=(PAD, 0))
        self.cmd_var = tk.StringVar()
        entry = ttk.Entry(cmd, textvariable=self.cmd_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda e: self._run_cmd())
        ttk.Button(cmd, text="Do", width=5, command=self._run_cmd).pack(side="left", padx=(PAD, 0))
        ttk.Label(box, text="e.g. go 3; turn 90; go -1", style="Key.TLabel").pack(anchor="w")
        return box

    def _voice_box(self, parent) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text="Voice", padding=PAD)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="Voice").pack(side="left")
        self.voice_var = tk.StringVar(value=VOICES[0])
        ttk.Combobox(row, textvariable=self.voice_var, values=VOICES, state="readonly", width=20
                     ).pack(side="left", padx=PAD)

        self.chatbox_var = tk.BooleanVar(value=False)
        self.barge_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(box, text="Also post replies to the chatbox", variable=self.chatbox_var
                        ).pack(anchor="w", pady=(PAD, 0))
        ttk.Checkbutton(box, text="Stop talking when talked over", variable=self.barge_var).pack(anchor="w")
        self.loop_btn = ttk.Button(box, text="Start voice loop", command=self._toggle_loop)
        self.loop_btn.pack(fill="x", pady=(PAD, 0))
        ttk.Label(box, text="Answers what it hears with \"I heard you say ...\"",
                  style="Key.TLabel").pack(anchor="w")

        ttk.Separator(box).pack(fill="x", pady=PAD)
        sp = ttk.Frame(box)
        sp.pack(fill="x")
        self.speak_var = tk.StringVar()
        e = ttk.Entry(sp, textvariable=self.speak_var)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self._speak())
        ttk.Button(sp, text="Speak", width=7, command=self._speak).pack(side="left", padx=(PAD, 0))
        ttk.Label(box, text="Says it out loud with push-to-talk", style="Key.TLabel").pack(anchor="w")
        return box

    def _chat_box(self, parent) -> ttk.LabelFrame:
        box = ttk.LabelFrame(parent, text="Chatbox", padding=PAD)
        self.chat_text = tk.Text(box, height=5, wrap="word", font=("Segoe UI", 10), relief="solid",
                                 borderwidth=1)
        self.chat_text.pack(fill="both", expand=True)
        self.chat_text.bind("<Control-Return>", lambda e: (self._send_chat(), "break")[1])
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(PAD, 0))
        self.typing_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Typing indicator", variable=self.typing_var,
                        command=lambda: self.app.typing(self.typing_var.get())).pack(side="left")
        ttk.Button(row, text="Send", width=7, command=self._send_chat).pack(side="right")
        ttk.Label(box, text="Long text goes out in 144-character pages (Ctrl+Enter sends)",
                  style="Key.TLabel", wraplength=240, justify="left").pack(anchor="w")
        return box

    # -- actions

    def _go(self, direction: str) -> None:
        try:
            d = abs(float(self.dist.get()))
        except (tk.TclError, ValueError):
            d = 1.0
        metres = -d if direction in ("back", "left") else d
        self.app.move(metres, run=self.run_var.get(), strafe=direction in ("left", "right"))

    def _run_cmd(self) -> None:
        line = self.cmd_var.get().strip()
        if line:
            self.app.command(line)
            self.cmd_var.set("")

    def _toggle_loop(self) -> None:
        if self.state.get("loop"):
            self.app.stop_loop()
        else:
            self.app.start_loop(self.voice_var.get(), chatbox=self.chatbox_var.get(),
                                barge_in=self.barge_var.get())

    def _speak(self) -> None:
        text = self.speak_var.get().strip()
        if text and self.app.speak(text, self.voice_var.get()):
            self.speak_var.set("")

    def _send_chat(self) -> None:
        text = self.chat_text.get("1.0", "end").strip()
        if text:
            self.app.chat(text)
            self.chat_text.delete("1.0", "end")

    # -- events and status

    def _on_event(self, kind: str, text: str = "", **data) -> None:
        self.events.put((time.time(), kind, text))   # any thread

    def _drain(self) -> None:
        lines = []
        try:
            while True:
                lines.append(self.events.get_nowait())
        except queue.Empty:
            pass
        if lines:
            self.text.configure(state="normal")
            at_end = self.text.yview()[1] > 0.98
            for t, kind, text in lines:
                self.text.insert("end", datetime.fromtimestamp(t).strftime("%H:%M:%S  "), "time")
                self.text.insert("end", f"{kind:<6}", kind)
                self.text.insert("end", f"  {text}\n")
            if int(self.text.index("end-1c").split(".")[0]) > 2000:
                self.text.delete("1.0", "500.0")
            self.text.configure(state="disabled")
            if at_end:
                self.text.see("end")
        if not self._closing:
            self.root.after(100, self._drain)

    def _poll_status(self) -> None:
        while not self._closing:
            try:
                self.state = self.app.status()
            except Exception as e:
                self.state = {"error": str(e)}
            time.sleep(0.4)

    def _show_status(self) -> None:
        s = self.state
        if s:
            v = self.status_vars
            if not s.get("vrchat"):
                v["vrchat"].set("not running")
            elif s.get("osc_heard_ago") is not None and s["osc_heard_ago"] < 30:
                v["vrchat"].set("connected")
            else:
                v["vrchat"].set("running, OSC quiet")
            busy = s.get("busy", [])
            if "loop" in busy and not s.get("loop"):
                v["loop"].set("starting ...")
            elif s.get("loop"):
                v["loop"].set("speaking" if s.get("speaking") else
                              "hearing someone" if s.get("hearing") else "listening")
            else:
                v["loop"].set("speaking" if s.get("speaking") else "off")
            v["mic"].set("open (talking)" if s.get("ptt_held") else "closed")
            moving = s.get("current") or "idle"
            if s.get("queued"):
                moving += f"  (+{len(s['queued'])} queued)"
            v["moving"].set(moving)
            self.loop_btn.configure(text="Stop voice loop" if s.get("loop") else "Start voice loop")
            hot = s.get("hotkey")
            self.foot_var.set((f"Kill switch: {hot.replace('+', ' + ').title()} works from any window.   "
                               if hot else "Kill switch off.   ") + "Esc here = Stop.")
        if not self._closing:
            self.root.after(300, self._show_status)

    def close(self) -> None:
        self._closing = True
        try:
            self.app.close()
        finally:
            self.root.destroy()


def main() -> None:
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)   # sharp text on scaled displays; before Tk starts
    except Exception:
        pass
    root = tk.Tk()
    Menu(root)
    root.mainloop()


if __name__ == "__main__":
    main()
