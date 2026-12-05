#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Proxy Watchdog — 日本优先的代理自动切换器。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import signal
import socket
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import requests

BASE_DIR = Path(__file__).resolve().parent

# ==================== 配置（按需修改） ====================
API_BASE = os.environ.get("CLASH_API_BASE", "http://127.0.0.1:9097")
API_SECRET = os.environ.get("CLASH_API_SECRET")
if API_SECRET is None:
    secret_file = BASE_DIR / "proxy-watchdog.secret"
    try:
        API_SECRET = secret_file.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        API_SECRET = ""

CHECK_INTERVAL = 5           # 正常情况下每轮开始的目标间隔（秒）
LATENCY_LIMIT = 120          # 当前节点超过此延迟时回退，日本节点低于此值时可切回
SAMPLES = 3                  # 当前节点采样次数（要准）
JAPAN_BATCH = 6              # 正常使用非日本节点时，每轮轮测的日本节点数
SAMPLE_GAP = 0.1             # 同一节点两次采样间隔（秒），避免连续请求互相干扰
MIN_SAMPLES = 2              # 至少成功几次才算可用
JAPAN_NAME = re.compile(r"🇯🇵|日本|(?<![a-z])(?:japan|jp)(?![a-z])", re.IGNORECASE)
TEST_TIMEOUT = 2000          # 单次测速超时（毫秒），超时快速失败不死等
MAX_WORKERS = 3              # 并发数：实测 2-3 最稳，更高会互相争抢制造假超时
RELIEF_GAIN = 40              # 无达标候选时，允许提前切一次到至少快 40 ms 的节点
FOLLOW_SYSTEM_PROXY = False  # 是否跟随 Windows 系统代理开关（TUN 模式请保持 False）
MANAGED_GROUPS: list[str] = []   # 留空 = 自动发现；如 ["🚀节点选择"] 可强制指定
TEST_URL = "https://www.gstatic.com/generate_204"

LOG_FILE = "proxy-watchdog.log"
HEARTBEAT_FILE = "proxy-watchdog.heartbeat"
MEMORY_FILE = "proxy-memory.json"
LOCK_PORT = 47621
LOG_MAX_BYTES = 1024 * 1024
# =========================================================

if sys.platform == "win32":
    try:
        import winreg
    except ImportError:
        winreg = None
else:
    winreg = None


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fmt_delay(delay: int | None) -> str:
    return "超时" if delay is None else f"{delay} ms"


class Logger:
    """日志始终落盘，控制台输出仅在存在标准流时启用。"""

    def __init__(self, path: Path, console: bool, on_log: Callable[[str], None] | None = None):
        self.path = path
        self.console = console and getattr(sys, "stdout", None) is not None
        self.on_log = on_log
        self._lock = threading.Lock()

    def log(self, msg: str):
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        with self._lock:
            try:
                if self.path.exists() and self.path.stat().st_size > LOG_MAX_BYTES:
                    self.path.replace(self.path.with_suffix(".log.1"))
            except Exception:
                pass
            try:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass
            if self.console:
                try:
                    print(line, flush=True)
                except Exception:
                    pass
            if self.on_log:
                self.on_log(line)


class ClashAPI:
    def __init__(self, base_url: str, secret: str):
        self.base = base_url.rstrip("/")
        self.secret = secret
        self.session = self._new_session()

    def _new_session(self) -> requests.Session:
        s = requests.Session()
        s.trust_env = False
        s.headers.update({
            "Authorization": f"Bearer {self.secret}",
            "Content-Type": "application/json",
        })
        return s

    def reset_session(self):
        try:
            self.session.close()
        except Exception:
            pass
        self.session = self._new_session()

    def _get(self, path: str) -> dict:
        r = self.session.get(f"{self.base}{path}", timeout=(2, 3))
        if r.status_code >= 400:
            raise RuntimeError(f"GET {path} 返回 HTTP {r.status_code}: {r.text[:100]}")
        return r.json()

    def get_proxies(self) -> dict:
        return self._get("/proxies")["proxies"]

    def get_group(self, group: str) -> dict:
        return self._get(f"/proxies/{quote(group, safe='')}")

    def switch_proxy(self, group: str, target: str) -> bool:
        r = self.session.put(
            f"{self.base}/proxies/{quote(group, safe='')}",
            json={"name": target},
            timeout=(2, 3),
        )
        if r.status_code >= 400:
            raise RuntimeError(f"切换失败 HTTP {r.status_code}: {r.text[:100]}")
        return r.status_code in (200, 204)

    def test_delay(self, name: str) -> int | None:
        try:
            with self._new_session() as session:
                r = session.get(
                    f"{self.base}/proxies/{quote(name, safe='')}/delay",
                    params={"url": TEST_URL, "timeout": TEST_TIMEOUT},
                    timeout=(2, TEST_TIMEOUT / 1000 + 1),
                )
                if r.status_code != 200:
                    return None
                delay = r.json().get("delay")
                return delay if type(delay) is int and delay > 0 else None
        except (requests.RequestException, ValueError):
            return None

    def measure(self, name: str, samples: int = 1,
                min_success: int | None = None,
                stop: threading.Event | None = None) -> int | None:
        """多次采样取中位数。采样之间留间隔，避免连续请求把延迟测虚高。"""
        samples = max(1, samples)
        if min_success is None:
            min_success = min(samples, MIN_SAMPLES)
        values = []
        for i in range(samples):
            if stop is not None and stop.is_set():
                return None
            delay = self.test_delay(name)
            if delay is not None:
                values.append(delay)
            # 早停：已经连续失败、剩余次数不足以达标时不必再等
            if len(values) + samples - i - 1 < min_success:
                return None
            if i < samples - 1:
                if stop is None:
                    time.sleep(SAMPLE_GAP)
                elif stop.wait(SAMPLE_GAP):
                    return None
        if len(values) < min_success:
            return None
        values.sort()
        return values[len(values) // 2]

    def test_nodes(self, names: list[str], stop: threading.Event) -> dict[str, int | None]:
        """低并发初测。需要切换时，再复测领先的候选。"""
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {name: pool.submit(self.measure, name, stop=stop) for name in names}
            return {name: future.result() for name, future in futures.items()}


def is_system_proxy_on() -> bool:
    if winreg is None:
        return True
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        )
        enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
        key.Close()
        return enabled == 1
    except Exception:
        return True   # 读不到时不要误判为关闭而长期暂停


def get_group_names(proxies: dict) -> set[str]:
    """组名集合。注意节点名同样出现在 proxies 的 key 中，不可直接 set(proxies)。"""
    return {
        p.get("name") for p in proxies.values()
        if p.get("type") in ("Selector", "URLTest", "Direct", "Reject",
                             "Fallback", "LoadBalance")
    }


def find_managed_groups(proxies: dict) -> list[dict]:
    """只挑真正选节点的入口组，排除 GLOBAL / URLTest / 链式引用组。"""
    group_names = get_group_names(proxies)
    groups = []
    for proxy in proxies.values():
        if proxy.get("type") != "Selector":
            continue
        name = proxy.get("name", "")
        current = proxy.get("now", "")
        nodes = proxy.get("all", [])
        if name.upper() == "GLOBAL":
            continue
        if not current or current in ("DIRECT", "REJECT") or current in group_names:
            continue   # 指向其他组 = 链式组，不是实际入口
        if len(nodes) < 5:
            continue
        groups.append(proxy)
    if MANAGED_GROUPS:
        groups = [g for g in groups if g["name"] in MANAGED_GROUPS]
    return groups


def is_japan(name: str) -> bool:
    return JAPAN_NAME.search(name) is not None


def history_delay(proxy: dict) -> int | None:
    """优先用同一测速地址的最近记录给候选排序。"""
    history = (proxy.get("extra") or {}).get(TEST_URL, {}).get("history")
    for item in reversed(history or proxy.get("history") or []):
        delay = item.get("delay")
        if isinstance(delay, (int, float)):
            return int(delay) if delay > 0 else None
    return None


@dataclass
class FallbackScan:
    members: frozenset[str]
    current: str
    pending: deque[str]
    delays: dict[str, int | None] = field(default_factory=dict)
    relief_used: bool = False


def confirm_best(
    api: ClashAPI, delays: dict[str, int | None], ceiling: float, stop: threading.Event,
) -> tuple[str, int] | None:
    """以两次测速的较高值排名。初测已经慢于领先值的候选无需复测。"""
    best = None
    ranked = sorted((delay, node) for node, delay in delays.items() if delay is not None)
    for first, node in ranked:
        if first >= ceiling or stop.wait(SAMPLE_GAP):
            break
        second = api.test_delay(node)
        delay = max(first, second) if second is not None else None
        delays[node] = delay
        if delay is not None and delay < ceiling:
            best = (node, delay)
            ceiling = delay
    return best


def write_heartbeat(status: str, detail: dict | None = None):
    try:
        payload = {"time": now_iso(), "pid": os.getpid(), "status": status}
        if detail:
            payload.update(detail)
        (BASE_DIR / HEARTBEAT_FILE).write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def update_memory(delays: dict):
    """沿用已有的 proxy-memory.json，记录各节点历史表现。"""
    try:
        path = BASE_DIR / MEMORY_FILE
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        stamp = now_iso()
        for name, delay in delays.items():
            rec = data.setdefault(name, {"tests": 0, "good": 0, "total_delay": 0,
                                         "last_good": None})
            rec["tests"] += 1
            if delay is not None:
                rec["good"] += 1
                rec["total_delay"] += delay
                rec["last_good"] = stamp
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def acquire_single_instance() -> socket.socket | None:
    """防止多个 watchdog 同时切代理、互相打架。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(1)
        return sock
    except OSError:
        sock.close()
        return None


def check_group(
    api, group, proxies, group_names, stop, japan_offsets, logger, report, dry_run, fallback_scans,
):
    name = group["name"]
    current = group["now"]
    nodes = [n for n in dict.fromkeys(group["all"])
             if n not in group_names and n not in ("DIRECT", "REJECT")]
    current_delay = api.measure(current, SAMPLES, stop=stop)
    if stop.is_set():
        return current, {}

    delays = {current: current_delay}
    logger.log(f"[{name}] 当前 {current} · {fmt_delay(current_delay)}")
    report("运行中", name, current, current_delay, "检查当前节点")

    degraded = current_delay is None or current_delay > LATENCY_LIMIT
    scan = None
    if degraded:
        members = frozenset(nodes)
        scan = fallback_scans.get(name)
        if scan is None or scan.members != members or scan.current != current:
            ranked = sorted(
                (node for node in nodes if node != current),
                key=lambda node: history_delay(proxies.get(node, {})) or sys.maxsize,
            )
            scan = FallbackScan(members, current, deque(ranked))
            fallback_scans[name] = scan
        candidates = [scan.pending.popleft() for _ in range(min(MAX_WORKERS, len(scan.pending)))]
        ceiling = current_delay if current_delay is not None else float("inf")
        if scan.pending and current_delay is not None:
            relief_ceiling = current_delay - RELIEF_GAIN + 1 if not scan.relief_used else 0
            ceiling = max(LATENCY_LIMIT + 1, relief_ceiling)
        reason = "当前节点超时" if current_delay is None else f"当前延迟超过 {LATENCY_LIMIT} ms"
        stage = f"{reason}，复测本批 {len(candidates)} 个候选，另有 {len(scan.pending)} 个待轮测"
    elif not is_japan(current):
        japan = [n for n in nodes if is_japan(n)]
        offset = japan_offsets.get(name, 0) % len(japan) if japan else 0
        candidates = japan[offset:offset + JAPAN_BATCH]
        if japan:
            japan_offsets[name] = (offset + len(candidates)) % len(japan)
        ceiling = LATENCY_LIMIT
        reason = f"日本节点复测低于 {LATENCY_LIMIT} ms"
        stage = f"轮测日本节点 {offset + 1}–{offset + len(candidates)} / {len(japan)}"
    else:
        japan_offsets.pop(name, None)
        logger.log(f"[{name}] 日本节点延迟达标，保持连接")
        report("运行中", name, current, current_delay, "日本节点延迟达标，保持连接")
        fallback_scans.pop(name, None)
        return current, delays

    if not degraded:
        fallback_scans.pop(name, None)
    if candidates:
        logger.log(f"[{name}] {stage}")
        report("运行中", name, current, current_delay, stage)
    scanned = api.test_nodes(candidates, stop) if candidates else {}
    if stop.is_set():
        return current, delays
    if scan is not None:
        scan.delays.update(scanned)
    final_batch = scan is not None and not scan.pending
    if final_batch:
        # 候选已逐轮初测。仅复测可能低于当前节点或领先候选的节点。
        compared = {node: delay for node, delay in scan.delays.items() if node != current}
        fallback_scans.pop(name, None)
    else:
        compared = scanned
    best = confirm_best(api, compared, ceiling, stop)
    if scan is not None:
        scan.delays.update(compared)
    delays.update({node: compared[node] for node in scanned})
    if stop.is_set():
        return current, delays

    if best is None:
        if scan is not None:
            if not final_batch:
                detail = "本批未发现合适的替换节点，下轮继续测速"
            elif current_delay is None and all(delay is None for delay in compared.values()):
                detail = "所有节点均无有效测速结果，保持当前节点"
            else:
                detail = "全组轮测结束，未测得更快的可用节点"
        else:
            detail = "本轮无达标日本节点，保持连接" if candidates else "组内无日本候选，保持连接"
        logger.log(f"[{name}] {detail}")
        report("运行中", name, current, current_delay, detail)
        return current, delays

    target, target_delay = best
    if scan is not None:
        if final_batch:
            reason += "，切换到全组轮测中复测最快的节点"
        elif target_delay <= LATENCY_LIMIT:
            reason += "，快速切换到本批复测最快的达标节点"
        else:
            reason += "，先切换到更快节点，继续轮测"
    change = f"{current}（{fmt_delay(current_delay)}） → {target}（{fmt_delay(target_delay)}）"
    logger.log(f"[{name}] 准备切换 · {reason} · {change}")
    if dry_run:
        fallback_scans.pop(name, None)
        logger.log(f"[{name}] 仅测速预演，保留当前节点")
        report("运行中", name, current, current_delay, f"预演 · {reason}")
        return current, delays
    latest = api.get_group(name)
    if stop.is_set():
        return current, delays
    if latest.get("now") != current or target not in latest.get("all", []):
        fallback_scans.pop(name, None)
        logger.log(f"[{name}] 测速期间节点配置已变更，下轮重新检查")
        report("运行中", name, current, current_delay, "节点配置已变更，下轮重新检查")
        return current, delays
    if not api.switch_proxy(name, target):
        fallback_scans.pop(name, None)
        raise RuntimeError(f"{name} 切换失败，控制器未确认操作")
    if scan is not None and not final_batch:
        if target_delay <= LATENCY_LIMIT:
            fallback_scans.pop(name, None)
        else:
            scan.relief_used = True
            scan.current = target
            if current in scan.members:
                scan.pending.append(current)
    logger.log(f"[{name}] 已切换 · {reason} · {change}")
    report("运行中", name, target, target_delay, reason)
    return target, delays


def run(
    once: bool, dry_run: bool, console: bool, *,
    stop: threading.Event | None = None,
    on_log: Callable[[str], None] | None = None,
    on_status: Callable[[str, str, str, int | None, str], None] | None = None,
):
    stop = stop if stop is not None else threading.Event()
    logger = Logger(BASE_DIR / LOG_FILE, console, on_log)

    def report(status: str, group="", node="", delay=None, detail=""):
        if on_status is not None:
            on_status(status, group, node, delay, detail)

    lock = acquire_single_instance()
    if lock is None:
        detail = "另一个监控实例已运行。关闭旧实例后再开启。"
        logger.log(detail)
        report("无法开启", detail=detail)
        return

    api = ClashAPI(API_BASE, API_SECRET)
    previous_signals = {}
    japan_offsets: dict[str, int] = {}
    fallback_scans: dict[str, FallbackScan] = {}
    error_count = 0

    def handle_exit(signum, frame):
        stop.set()

    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous_signals[sig] = signal.signal(sig, handle_exit)

        logger.log(f"代理监控已开启 · 日本优先 · 阈值 {LATENCY_LIMIT} ms · 低延迟快速回退")
        report("连接中", detail="正在连接 Clash Verge")
        while not stop.is_set():
            cycle_start = time.monotonic()
            try:
                if FOLLOW_SYSTEM_PROXY and not is_system_proxy_on():
                    report("已暂停", detail="Windows 系统代理已关闭")
                    write_heartbeat("系统代理关闭，已暂停")
                else:
                    proxies = api.get_proxies()
                    group_names = get_group_names(proxies)
                    groups = find_managed_groups(proxies)
                    all_delays = {}
                    active_groups = {}
                    if not groups:
                        detail = "未找到可管理的节点选择组，请检查 Clash Verge 的当前选择"
                        logger.log(detail)
                        report("等待节点", detail=detail)

                    for group in groups:
                        if stop.is_set():
                            break
                        selected, delays = check_group(
                            api, group, proxies, group_names, stop, japan_offsets,
                            logger, report, dry_run, fallback_scans,
                        )
                        all_delays.update(delays)
                        active_groups[group["name"]] = selected

                    if all_delays:
                        update_memory(all_delays)
                    if not stop.is_set():
                        write_heartbeat("运行中" if groups else "等待节点", {
                            "groups": active_groups, "cycle_errors": error_count,
                        })
                error_count = 0
            except Exception as exc:
                error_count += 1
                logger.log(f"第 {error_count} 次异常 · {type(exc).__name__} · {exc}")
                report("连接异常", detail="检查 Clash Verge 和控制器连接。监控会自动重试。")
                write_heartbeat("异常中", {"error": f"{type(exc).__name__}: {exc}"})
                if error_count >= 5:
                    api.reset_session()
                    error_count = 0

            if once:
                break
            remaining = CHECK_INTERVAL - (time.monotonic() - cycle_start)
            stop.wait(max(0.0, remaining))
    finally:
        for sig, previous in previous_signals.items():
            signal.signal(sig, previous)
        api.session.close()
        with lock:
            write_heartbeat("已停止")
            logger.log("代理监控已停止")
        report("已停止", detail="点击开启监控可恢复自动切换")


def main():
    parser = argparse.ArgumentParser(description="Clash 低延迟节点锁定器")
    parser.add_argument("--once", action="store_true", help="只跑一轮后退出（用于自检）")
    parser.add_argument("--dry-run", action="store_true", help="只测速不切换")
    parser.add_argument("--console", action="store_true", help="强制输出到控制台")
    args = parser.parse_args()
    console = args.console or getattr(sys, "stdout", None) is not None
    run(once=args.once, dry_run=args.dry_run, console=console)


if __name__ == "__main__":
    main()
