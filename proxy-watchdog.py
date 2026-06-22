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

    def __init__(self, base_url: str, secret: str):
        self.base = base_url.rstrip("/")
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
        return self._put(f"/proxies/{group_name}", {"name": proxy_name})
