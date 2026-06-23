#!/usr/bin/env python3
"""
Proxy Watchdog — Clash Verge 代理延迟自动检测与切换
跟随系统代理开关。延迟 >= 140ms 触发切换。测速：新加坡→日本→台湾→美国。
"""

import time
import sys
import os
import signal
from datetime import datetime

import requests

# === Windows 编码修复 ===
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    import winreg

# === Config ===
API_BASE = "http://127.0.0.1:9097"
API_SECRET = "520520"
CHECK_INTERVAL = 7
SLOW_THRESHOLD = 100
DEAD_THRESHOLD = 250
TEST_URL = "https://www.gstatic.com/generate_204"
TEST_TIMEOUT = 5000

# 区域优先级：新加坡 > 日本 > 台湾 > 美国 > 其他
REGION_ORDER = ["🇸🇬", "🇯🇵", "🇹🇼", "🇺🇸"]


def region_rank(name: str) -> int:
    for i, flag in enumerate(REGION_ORDER):
        if flag in name:
            return i
    return len(REGION_ORDER)


def is_system_proxy_on() -> bool:
    """检测 Windows 系统代理是否开启"""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
        key.Close()
        return enabled == 1
    except Exception:
        return False


# === 工具函数 ===
def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def format_delay(delay: int | None) -> str:
    if delay is None:
        return "超时"
    return f"{delay}ms"


# === ClashAPI ===
class ClashAPI:
    def __init__(self, base_url: str, secret: str):
        self.base = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
        })

    def _get(self, path: str):
        r = self.session.get(f"{self.base}{path}", timeout=10)
        r.raise_for_status()
        return r.json()

    def _put(self, path: str, data: dict) -> bool:
        r = self.session.put(f"{self.base}{path}", json=data, timeout=10)
        r.raise_for_status()
        return r.status_code in (200, 204)

    def get_selectable_groups(self) -> list[dict]:
        groups = self._get("/group").get("proxies", [])
        return [g for g in groups if g.get("type") in ("Selector",)]

    def is_chain_group(self, group: dict, all_group_names: set[str]) -> bool:
        now = group.get("now", "")
        if now in ("DIRECT", "REJECT"):
            return True
        if now in all_group_names:
            return True
        return False

    def test_delay(self, name: str) -> int | None:
        try:
            params = {"url": TEST_URL, "timeout": TEST_TIMEOUT}
            r = self.session.get(f"{self.base}/proxies/{name}/delay", params=params, timeout=8)
            return r.json().get("delay")
        except Exception:
            return None

    def switch_proxy(self, group: str, target: str) -> bool:
        log(f"  >> 切换: {group} → {target}")
        return self._put(f"/proxies/{group}", {"name": target})


# === 主逻辑 ===
def main():
    api = ClashAPI(API_BASE, API_SECRET)
    running = True

    def handle_exit(signum, frame):
        nonlocal running
        running = False
        log("收到退出信号，停止...")

    signal.signal(signal.SIGINT, handle_exit)

    # 启动 banner 只打一次
    log("Proxy Watchdog 启动")
    log(f"阈值:{SLOW_THRESHOLD}ms 死线:{DEAD_THRESHOLD}ms 间隔:{CHECK_INTERVAL}s")
    log(f"顺序: 新加坡→日本→台湾→美国")
    log("跟随系统代理，Ctrl+C 退出")
    log("─" * 40)

    last_proxy_state = None
    cycle = 0

    while running:
        try:
            # 检测系统代理开关
            proxy_on = is_system_proxy_on()

            if proxy_on != last_proxy_state:
                if proxy_on:
                    log("🟢 系统代理已开启，开始监控")
                else:
                    log("🔴 系统代理已关闭，暂停监控")
                last_proxy_state = proxy_on

            if not proxy_on:
                time.sleep(CHECK_INTERVAL)
                continue

            cycle += 1

            # 每 5 个周期清屏
            if cycle % 5 == 0:
                os.system("cls")

            groups = api.get_selectable_groups()
            if not groups:
                time.sleep(CHECK_INTERVAL)
                continue

            # 收集所有组名（含 URLTest 等，用于过滤链式引用）
            all_groups = api._get("/group").get("proxies", [])
            all_names = {g["name"] for g in all_groups}

            for g in groups:
                group_name = g["name"]
                current = g.get("now")
                nodes = g.get("all", [])
                if not current or not nodes:
                    continue

                if api.is_chain_group(g, all_names):
                    continue

                delay = api.test_delay(group_name)

                if delay is not None and delay < SLOW_THRESHOLD:
                    log(f"[{group_name}] {current} ({format_delay(delay)}) ✓")
                    continue

                # 超标 → 遍历
                log(f"[{group_name}] {current} ({format_delay(delay)}) ⚠ 超阈值")

                sorted_nodes = sorted(nodes, key=lambda n: (region_rank(n), nodes.index(n)))

                best_name = None
                best_delay = 999999

                for i, node in enumerate(sorted_nodes):
                    d = api.test_delay(node)
                    s = "✓" if d is not None and d < SLOW_THRESHOLD else \
                        "⚠" if d is not None and d < DEAD_THRESHOLD else "✗"
                    log(f"  [{i+1}/{len(sorted_nodes)}] {node} → {format_delay(d)} {s}")

                    if d is not None and d < DEAD_THRESHOLD and d < best_delay:
                        best_name = node
                        best_delay = d

                    if d is not None and d < SLOW_THRESHOLD:
                        break

                if best_name is None:
                    log(f"  └ ❌ 全 dead，无法切换")
                elif best_name == current:
                    log(f"  └ ✓ 当前已最优: {best_name} ({best_delay}ms)")
                else:
                    api.switch_proxy(group_name, best_name)

            time.sleep(CHECK_INTERVAL)

        except requests.exceptions.ConnectionError:
            log("⚠ API 连接失败，重试...")
            time.sleep(CHECK_INTERVAL)
        except requests.exceptions.Timeout:
            log("⚠ API 超时，重试...")
            time.sleep(CHECK_INTERVAL)
        except Exception as e:
            log(f"⚠ 错误: {type(e).__name__}: {e}")
            time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
