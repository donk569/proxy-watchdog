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
