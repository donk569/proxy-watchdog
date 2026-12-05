from __future__ import annotations

import argparse
import queue
import runpy
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk


PAGE = "#edf1f5"
PANEL = "#ffffff"
INK = "#182733"
MUTED = "#526474"
NAVY = "#183849"
MINT = "#9ee8ca"
FONT = "Microsoft YaHei UI"
MONO = "Consolas"
LOG_LIMIT = 600


class WatchdogWindow:
    def __init__(self, root: tk.Tk, watchdog: dict):
        self.root = root
        self.watchdog = watchdog
        self.events = queue.SimpleQueue()
        self.stop_event = None
        self.closing = False
        self.log_lines = 0
        self.status = tk.StringVar(value="已停止")
        self.node = tk.StringVar(value="—")
        self.group = tk.StringVar()
        self.delay = tk.StringVar(value="—")
        self.detail = tk.StringVar(value="点击开启监控，开始测速与自动切换")

        root.title("代理监控")
        root.geometry("900x620")
        root.minsize(700, 490)
        root.configure(background=PAGE)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Control.TButton", padding=(17, 9), font=(FONT, 10),
                        background=PANEL, foreground=INK, bordercolor="#bcc9d2")
        style.configure("Start.Control.TButton", background=NAVY, foreground=PANEL, bordercolor=NAVY)
        style.map("Control.TButton", background=[("active", "#dbe5ed")],
                  foreground=[("disabled", "#697985")])
        style.map("Start.Control.TButton",
                  background=[("disabled", "#e0e7ec"), ("active", "#23546a")],
                  foreground=[("disabled", "#697985")])

        page = tk.Frame(root, bg=PAGE, padx=24, pady=20)
        page.pack(fill="both", expand=True)
        header = tk.Frame(page, bg=PAGE)
        header.pack(fill="x")
        tk.Label(header, text="代理监控", bg=PAGE, fg=INK, font=(FONT, 22, "bold")).pack(side="left")
        self.stop_button = ttk.Button(header, text="停止监控", command=self.stop,
                                      style="Control.TButton", state="disabled")
        self.stop_button.pack(side="right", padx=(8, 0))
        self.start_button = ttk.Button(header, text="开启监控", command=self.start,
                                       style="Start.Control.TButton")
        self.start_button.pack(side="right")

        limit, interval = watchdog["LATENCY_LIMIT"], watchdog["CHECK_INTERVAL"]
        policy = f"日本优先  ·  切换阈值 {limit} ms  ·  常规检查 {interval} 秒"
        tk.Label(page, text=policy, bg=PAGE, fg=MUTED, font=(FONT, 10)).pack(anchor="w", pady=(2, 15))

        current = tk.Frame(page, bg=NAVY, padx=18, pady=13)
        current.pack(fill="x")
        current.columnconfigure(0, weight=1)
        tk.Label(current, textvariable=self.status, bg=NAVY, fg=MINT, font=(FONT, 10, "bold")).grid(
            row=0, column=0, sticky="w")
        tk.Label(current, text="当前节点延迟", bg=NAVY, fg="#c3d8e1", font=(FONT, 9)).grid(
            row=0, column=1, sticky="e")
        node = tk.Label(current, textvariable=self.node, bg=NAVY, fg=PANEL, font=(FONT, 15, "bold"),
                        wraplength=480, justify="left")
        node.grid(row=1, column=0, sticky="w", pady=(3, 1))
        current.bind("<Configure>", lambda event: node.configure(wraplength=max(230, event.width - 220)))
        tk.Label(current, textvariable=self.delay, bg=NAVY, fg=MINT, font=(MONO, 24, "bold")).grid(
            row=1, column=1, rowspan=2, sticky="e", padx=(16, 0))
        tk.Label(current, textvariable=self.group, bg=NAVY, fg="#c3d8e1", font=(FONT, 9)).grid(
            row=2, column=0, sticky="w")
        tk.Label(page, textvariable=self.detail, bg=PAGE, fg=INK, font=(FONT, 10)).pack(
            anchor="w", pady=(8, 16))

        tk.Label(page, text="测速与切换记录", bg=PAGE, fg=INK, font=(FONT, 12, "bold")).pack(
            anchor="w", pady=(0, 7))
        log_panel = tk.Frame(page, bg=PANEL, highlightbackground="#ccd6dd", highlightthickness=1)
        log_panel.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(log_panel, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.log = tk.Text(log_panel, bg=PANEL, fg=INK, font=(FONT, 10), wrap="word",
                           padx=12, pady=9, spacing3=3, bd=0, highlightthickness=0,
                           yscrollcommand=scrollbar.set, height=6, state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.log.yview)
        self.log.tag_configure("time", foreground=MUTED, font=(MONO, 10))
        self.log.tag_configure("switch", foreground="#176448", font=(FONT, 10, "bold"))
        self.log.tag_configure("error", foreground="#963d36")
        self.start_button.focus_set()
        root.after(100, self.drain_events)

    def start(self):
        if self.stop_event is not None:
            return
        self.stop_event = threading.Event()
        self.status.set("开启中")
        self.node.set("—")
        self.group.set("")
        self.delay.set("—")
        self.detail.set("正在启动代理监控")
        self.start_button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        threading.Thread(target=self.monitor, args=(self.stop_event,), daemon=True).start()

    def monitor(self, stop: threading.Event):
        try:
            self.watchdog["run"](
                once=False, dry_run=False, console=False, stop=stop,
                on_log=lambda line: self.events.put(("log", line)),
                on_status=lambda *state: self.events.put(("status", state)),
            )
        except Exception as exc:
            self.events.put(("log", f"[{datetime.now():%H:%M:%S}] 监控异常 · {exc}"))
            self.events.put(("status", ("监控异常", "", "", None, "监控已退出，可重新开启")))
        finally:
            self.events.put(("done", None))

    def stop(self):
        if self.stop_event is not None:
            self.stop_event.set()
            self.stop_button.state(["disabled"])
            self.status.set("停止中")
            self.detail.set("等待正在执行的检测或切换结束")

    def close(self):
        if self.stop_event is None:
            self.root.destroy()
        else:
            self.closing = True
            self.stop()

    def append_log(self, line: str):
        timestamp, _, message = line.partition("] ")
        tag = "switch" if "已切换 ·" in message else ""
        if "异常 ·" in message or "另一个监控实例" in message:
            tag = "error"
        at_end = self.log.yview()[1] >= 0.999
        self.log.configure(state="normal")
        self.log.insert("end", timestamp + "]  ", "time")
        self.log.insert("end", message + "\n", tag)
        if self.log_lines >= LOG_LIMIT:
            self.log.delete("1.0", "2.0")
        else:
            self.log_lines += 1
        if at_end:
            self.log.see("end")
        self.log.configure(state="disabled")

    def drain_events(self):
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == "log":
                self.append_log(data)
            elif kind == "status":
                status, group, node, delay, detail = data
                if self.stop_event is None or not self.stop_event.is_set() or status == "已停止":
                    self.status.set(status)
                    self.detail.set(detail)
                if group:
                    self.group.set(group)
                    self.node.set(node)
                    self.delay.set(f"{delay} ms" if delay is not None else "超时")
            elif kind == "done":
                self.stop_event = None
                if self.closing:
                    self.root.destroy()
                    return
                if self.status.get() == "停止中":
                    self.status.set("已停止")
                    self.detail.set("点击开启监控可恢复自动切换")
                self.start_button.state(["!disabled"])
                self.stop_button.state(["disabled"])
        self.root.after(100, self.drain_events)


def main():
    parser = argparse.ArgumentParser(description="Clash Verge 代理监控")
    parser.add_argument("--start", action="store_true", help="打开后立即开启监控")
    args = parser.parse_args()
    root = tk.Tk()
    try:
        watchdog = runpy.run_path(str(Path(__file__).with_name("proxy-watchdog.py")))
    except Exception as exc:
        root.withdraw()
        messagebox.showerror("代理监控", f"无法加载监控脚本。\n{exc}", parent=root)
        root.destroy()
        return
    window = WatchdogWindow(root, watchdog)
    if args.start:
        window.start()
    root.mainloop()


if __name__ == "__main__":
    main()
