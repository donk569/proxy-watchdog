#!/usr/bin/env python3
"""
Proxy Watchdog — Clash Verge 代理延迟自动检测与切换
仅全局模式生效。延迟 >= 120ms 触发测速，>= 250ms 视为 dead。
"""

import time
import json
import sys
import signal
from datetime import datetime

import requests

# === Windows 编码修复 ===
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# === Config ===
API_BASE = "http://127.0.0.1:9097"
API_SECRET = "set-your-secret"
CHECK_INTERVAL = 12          # 检测间隔（秒）
SLOW_THRESHOLD = 120         # 慢阈值（ms）
DEAD_THRESHOLD = 250         # 死节点阈值（ms）
TEST_URL = "https://www.gstatic.com/generate_204"
TEST_TIMEOUT = 5000          # 测速超时（ms）


# === 工具函数 ===
def log(msg: str):
    """带时间戳的日志输出"""
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def format_delay(delay: int | None) -> str:
    """格式化延迟显示"""
    if delay is None:
        return "超时"
    return f"{delay}ms"


# === ClashAPI ===
class ClashAPI:
    """封装 Clash Verge REST API 调用"""

    def __init__(self, base_url: str, secret: str, dry_run: bool = False):
        self.base = base_url.rstrip("/")
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
        })

    def _get(self, path: str) -> dict | list:
        """GET 请求，返回 JSON"""
        url = f"{self.base}{path}"
        resp = self.session.get(url, timeout=10)
        resp.raise_for_status()
        return resp.json()

    def _put(self, path: str, data: dict) -> bool:
        """PUT 请求"""
        url = f"{self.base}{path}"
        resp = self.session.put(url, json=data, timeout=10)
        resp.raise_for_status()
        return resp.status_code == 204 or resp.status_code == 200

    def get_mode(self) -> str:
        """获取当前代理模式: global / rule / direct"""
        config = self._get("/configs")
        return config.get("mode", "")

    def get_proxy_groups(self) -> list[dict]:
        """获取所有代理组信息"""
        return self._get("/group")

    def get_group_names(self) -> list[str]:
        """获取所有 Selector/URLTest 类型的代理组名"""
        groups = self._get("/group")
        selectable = []
        for g in groups:
            gtype = g.get("type", "")
            if gtype in ("Selector", "URLTest", "Fallback"):
                selectable.append(g["name"])
        return selectable

    def get_group_nodes(self, group_name: str) -> list[str]:
        """获取指定代理组的节点名列表（排除 now 自身）"""
        groups = self._get("/group")
        for g in groups:
            if g.get("name") == group_name:
                return g.get("all", [])
        return []

    def get_current_proxy(self, group_name: str) -> str | None:
        """获取指定代理组当前选中的节点"""
        groups = self._get("/group")
        for g in groups:
            if g.get("name") == group_name:
                return g.get("now")
        return None

    def get_proxy_delay(self, proxy_name: str) -> int | None:
        """从 /proxies/{name} 读取缓存的延迟（不触发新测速）"""
        try:
            proxy = self._get(f"/proxies/{proxy_name}")
            history = proxy.get("history", [])
            if history:
                return history[-1].get("delay")
        except Exception:
            pass
        return None

    def test_delay(self, proxy_name: str) -> int | None:
        """
        触发 API 测速，返回延迟（ms）或 None（超时/失败）
        GET /proxies/{name}/delay?url=...&timeout=...
        """
        try:
            path = f"/proxies/{proxy_name}/delay"
            url = f"{self.base}{path}"
            params = {"url": TEST_URL, "timeout": TEST_TIMEOUT}
            resp = self.session.get(url, params=params, timeout=8)
            data = resp.json()
            return data.get("delay")
        except Exception:
            return None

    def switch_proxy(self, group_name: str, proxy_name: str) -> bool:
        """
        切换代理组选中节点
        PUT /proxies/{group_name}  body: {"name": "节点名"}
        """
        if self.dry_run:
            log(f"  [DRY-RUN] 将切换 {group_name} → {proxy_name}")
            return True
        return self._put(f"/proxies/{group_name}", {"name": proxy_name})


# === Switcher ===
def find_fastest(api: ClashAPI, group_name: str) -> tuple[str | None, int | None, list[tuple[str, int]]]:
    """
    测速当前组所有节点，返回 (最快节点名, 延迟, 全部可用结果)
    过滤 dead 节点（> DEAD_THRESHOLD 或超时）
    """
    nodes = api.get_group_nodes(group_name)
    if not nodes:
        log(f"  └ 组 [{group_name}] 无节点")
        return None, None, []

    log(f"  ├ 测速 [{group_name}] 共 {len(nodes)} 个节点...")

    all_results: list[tuple[str, int | None]] = []
    for i, node in enumerate(nodes):
        delay = api.test_delay(node)
        status = "✓" if delay is not None and delay < SLOW_THRESHOLD else \
                 "⚠" if delay is not None and delay < DEAD_THRESHOLD else "✗"
        log(f"  │ [{i+1}/{len(nodes)}] {node} → {format_delay(delay)} {status}")
        all_results.append((node, delay))

    # 过滤可用节点：非超时 + 延迟 < DEAD_THRESHOLD
    alive = [(n, d) for n, d in all_results if d is not None and d < DEAD_THRESHOLD]
    if not alive:
        return None, None, all_results  # type: ignore

    alive.sort(key=lambda x: x[1])
    best_name, best_delay = alive[0]
    return best_name, best_delay, all_results  # type: ignore


def try_switch(api: ClashAPI, group_name: str, current: str) -> str | None:
    """
    测速并切换。返回新节点名（或 None 表未切换）。
    """
    best_name, best_delay, results = find_fastest(api, group_name)
    alive_count = sum(1 for _, d in results if d is not None and d < DEAD_THRESHOLD)

    if best_name is None:
        log(f"  └ ❌ 无可用节点 ({alive_count}/{len(results)} 存活)")
        return None

    if best_name == current:
        log(f"  └ ✓ 当前已是最优: {best_name} ({best_delay}ms) [{alive_count}/{len(results)} 存活]")
        return None

    log(f"  └ 🔄 切换: {current} → {best_name} ({best_delay}ms) [{alive_count}/{len(results)} 存活]")
    api.switch_proxy(group_name, best_name)
    return best_name


# === Monitor ===
def find_selectable_groups(api: ClashAPI) -> list[str]:
    """找到所有可切换的代理组"""
    groups = api.get_proxy_groups()
    selectable = []
    for g in groups:
        gtype = g.get("type", "")
        if gtype in ("Selector", "URLTest", "Fallback"):
            selectable.append(g["name"])
    return selectable


def main(dry_run: bool = False):
    """主循环"""
    api = ClashAPI(API_BASE, API_SECRET, dry_run=dry_run)

    running = True

    def handle_exit(signum, frame):
        nonlocal running
        running = False
        log("收到退出信号，停止监控...")

    signal.signal(signal.SIGINT, handle_exit)

    log("══════════════════════════════════════")
    log("Proxy Watchdog 启动")
    log(f"慢阈值: {SLOW_THRESHOLD}ms | 死阈值: {DEAD_THRESHOLD}ms | 间隔: {CHECK_INTERVAL}s")
    log(f"API: {API_BASE} | 测速URL: {TEST_URL}")
    log("仅全局模式生效，Ctrl+C 退出")
    log("══════════════════════════════════════")

    # 首次检测：列出可切换组
    try:
        selectable = find_selectable_groups(api)
        log(f"发现 {len(selectable)} 个可切换代理组: {selectable}")
    except Exception as e:
        log(f"⚠ 启动时获取代理组失败: {e}")
        selectable = []

    last_mode = None

    while running:
        try:
            # 1. 检查是否全局模式
            mode = api.get_mode()
            if mode != last_mode:
                log(f"模式变更: {last_mode} → {mode}")
                last_mode = mode

            if mode != "global":
                log(f"非全局模式 ({mode})，跳过检测")
                time.sleep(CHECK_INTERVAL)
                continue

            # 2. 刷新可切换组列表（订阅更新时组可能变化）
            selectable = find_selectable_groups(api)

            if not selectable:
                log("无可用代理组，跳过")
                time.sleep(CHECK_INTERVAL)
                continue

            # 3. 检查每个组的当前节点延迟
            slow_groups: list[tuple[str, str, int | None]] = []  # (组名, 当前节点, 延迟)

            for group_name in selectable:
                current = api.get_current_proxy(group_name)
                if not current:
                    continue
                delay = api.get_proxy_delay(current)
                if delay is None or delay >= SLOW_THRESHOLD:
                    slow_groups.append((group_name, current, delay))

            # 4. 全部正常 — 只打印一行
            if not slow_groups:
                # 打印第一个组的当前状态代表
                g = selectable[0]
                cur = api.get_current_proxy(g)
                d = api.get_proxy_delay(cur)
                log(f"[{g}] {cur} ({format_delay(d)}) ✓")
                time.sleep(CHECK_INTERVAL)
                continue

            # 5. 有慢组 — 触发测速和切换
            for group_name, current, delay in slow_groups:
                log(f"[{group_name}] {current} ({format_delay(delay)}) ⚠ 超阈值，开始测速...")
                try_switch(api, group_name, current)

            time.sleep(CHECK_INTERVAL)

        except requests.exceptions.ConnectionError:
            log("⚠ API 连接失败，重试中...")
            time.sleep(CHECK_INTERVAL)
        except requests.exceptions.Timeout:
            log("⚠ API 超时，重试中...")
            time.sleep(CHECK_INTERVAL)
        except Exception as e:
            log(f"⚠ 错误: {type(e).__name__}: {e}")
            time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    if dry:
        log("*** DRY-RUN 模式：只检测不切换 ***")
    main(dry_run=dry)
