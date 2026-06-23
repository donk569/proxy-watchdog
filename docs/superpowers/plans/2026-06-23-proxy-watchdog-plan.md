# Proxy Watchdog 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建自动检测 Clash Verge 代理延迟并在延迟过高时切换至最快节点的守护脚本。

**Architecture:** 单文件 Python 脚本 `proxy-watchdog.py`，内含 Config/ClashAPI/Monitor/Switcher 四个模块。通过 Clash REST API 读取模式、测速、切换节点。12 秒轮询间隔，仅全局模式生效。

**Tech Stack:** Python 3.14, requests 库, Clash Verge REST API (mihomo 内核)

---

### Task 1: 脚本骨架 + Config + ClashAPI 基础

**Files:**
- Create: `d:/桌面/梯子/proxy-watchdog.py`

- [ ] **Step 1: 写入脚本头部、配置常量和 ClashAPI 类**

```python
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
```

- [ ] **Step 2: 验证基础结构无语法错误**

Run:
```bash
python -c "import ast; ast.parse(open('d:/桌面/梯子/proxy-watchdog.py', encoding='utf-8').read()); print('Syntax OK')"
```

Expected: `Syntax OK`

- [ ] **Step 3: 验证 ClashAPI 可以连接**

临时在文件末尾添加测试代码运行：
```bash
cd d:/桌面/梯子 && python -c "
exec(open('proxy-watchdog.py', encoding='utf-8').read().split('# === Monitor ===')[0])
api = ClashAPI(API_BASE, API_SECRET)
mode = api._get('/configs')
print('API OK, mode:', mode.get('mode'))
"
```

Expected: `API OK, mode: global` 或当前 Clash 模式

- [ ] **Step 4: Commit**

```bash
cd d:/桌面/梯子 && git init && git add proxy-watchdog.py && git commit -m "feat: add proxy-watchdog skeleton with Config and ClashAPI"
```

---

### Task 2: ClashAPI 全部方法 + 工具函数

**Files:**
- Modify: `d:/桌面/梯子/proxy-watchdog.py` — 追加方法到 ClashAPI 类，添加 log/format_delay 工具函数

- [ ] **Step 1: 添加 ClashAPI 完整方法**

在 ClashAPI 类中追加：

```python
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
```

- [ ] **Step 2: 添加工具函数**

在 Config 段之后、ClashAPI 类之前插入：

```python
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
```

- [ ] **Step 3: 验证语法和导入**

Run:
```bash
python -c "import ast; ast.parse(open('d:/桌面/梯子/proxy-watchdog.py', encoding='utf-8').read()); print('Syntax OK')"
```

Expected: `Syntax OK`

- [ ] **Step 4: Commit**

```bash
cd d:/桌面/梯子 && git add proxy-watchdog.py && git commit -m "feat: add ClashAPI full methods and utility functions"
```

---

### Task 3: Monitor 主循环 + Switcher 逻辑

**Files:**
- Modify: `d:/桌面/梯子/proxy-watchdog.py` — 追加 Monitor 和 Switcher 部分

- [ ] **Step 1: 追加 Switcher 函数**

在 ClashAPI 类之后追加：

```python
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
```

- [ ] **Step 2: 追加主循环 Monitor**

```python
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


def main():
    """主循环"""
    api = ClashAPI(API_BASE, API_SECRET)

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
    main()
```

- [ ] **Step 3: 验证完整脚本语法**

Run:
```bash
python -c "
import ast
with open('d:/桌面/梯子/proxy-watchdog.py', encoding='utf-8') as f:
    ast.parse(f.read())
print('Syntax OK')
"
```

Expected: `Syntax OK`

- [ ] **Step 4: Commit**

```bash
cd d:/桌面/梯子 && git add proxy-watchdog.py && git commit -m "feat: add monitor loop and switcher logic"
```

---

### Task 4: 集成测试 + 边界处理

**Files:**
- Modify: `d:/桌面/梯子/proxy-watchdog.py` — 完善错误处理、时间格式化

- [ ] **Step 1: 干跑验证（不实际切换）**

添加 `--dry-run` 支持。修改 `switch_proxy` 方法：

在 `switch_proxy` 前添加：

```python
class ClashAPI:
    def __init__(self, base_url: str, secret: str, dry_run: bool = False):
        self.base = base_url.rstrip("/")
        self.dry_run = dry_run
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
        })
```

修改 `switch_proxy`：

```python
    def switch_proxy(self, group_name: str, proxy_name: str) -> bool:
        if self.dry_run:
            log(f"  [DRY-RUN] 将切换 {group_name} → {proxy_name}")
            return True
        return self._put(f"/proxies/{group_name}", {"name": proxy_name})
```

修改 `main()` 签名：

```python
def main(dry_run: bool = False):
    api = ClashAPI(API_BASE, API_SECRET, dry_run=dry_run)
    # ... rest
```

修改 `__main__` 块：

```python
if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    main(dry_run=dry)
```

- [ ] **Step 2: 运行 dry-run 验证**

```bash
cd d:/桌面/梯子 && timeout 30 python proxy-watchdog.py --dry-run
```

Expected: 输出日志，看到模式检测和延迟数据，但不实际切换。`[DRY-RUN]` 标记出现在切换操作上。

- [ ] **Step 3: 检查输出是否符合预期**

确认日志格式：
- `[HH:MM:SS]` 时间戳
- 全局/非全局模式识别
- 延迟显示（ms 或 超时）
- 慢阈值触发 ✓/⚠/✗ 标记
- 测速进度 `[i/N]`
- 切换前后的节点名和延迟

- [ ] **Step 4: Commit**

```bash
cd d:/桌面/梯子 && git add proxy-watchdog.py && git commit -m "feat: add --dry-run mode and finalize error handling"
```

---

### Task 5: 最终验证 + 使用文档

**Files:**
- Create: `d:/桌面/梯子/README.md` — 使用说明（可选）
- 或直接在脚本顶部 docstring 已包含

- [ ] **Step 1: 完整功能验证清单**

| 场景 | 预期行为 |
|------|----------|
| 启动时全局模式 | 显示启动信息，开始监控 |
| 启动时非全局模式 | 显示 "非全局模式，跳过检测" |
| 全局→rule 切换 | 显示模式变更，暂停检测 |
| rule→全局 切换 | 显示模式变更，恢复检测 |
| 延迟 < 120ms | 显示 ✓，不触发测速 |
| 延迟 >= 120ms | 显示 ⚠，触发测速并切换 |
| 延迟超时 | 显示 超时，触发测速 |
| 所有节点 dead | 显示 "无可用节点"，不切换 |
| 当前已最快 | 显示 "当前已是最优"，不切换 |
| Ctrl+C | 优雅退出 |
| API 不可达 | 显示连接失败，重试 |

- [ ] **Step 2: 实际运行观察 2-3 轮**

```bash
cd d:/桌面/梯子 && timeout 60 python proxy-watchdog.py
```

观察输出确认行为正确。

- [ ] **Step 3: Final commit**

```bash
cd d:/桌面/梯子 && git add -A && git commit -m "docs: add usage notes and verification checklist"
```

---

## 完整文件结构

```
d:/桌面/梯子/
├── proxy-watchdog.py          # 主脚本（单文件）
├── docs/
│   └── superpowers/
│       ├── specs/
│       │   └── 2026-06-23-proxy-watchdog-design.md
│       └── plans/
│           └── 2026-06-23-proxy-watchdog-plan.md
└── README.md                  # (可选) 使用说明
```

## 运行方式

```bash
# 正式运行（会实际切换节点）
python proxy-watchdog.py

# 干跑模式（只检测不切换）
python proxy-watchdog.py --dry-run
```
