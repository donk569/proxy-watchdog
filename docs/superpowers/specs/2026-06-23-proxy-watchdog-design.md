# Proxy Watchdog — 代理延迟自动检测与切换

**日期:** 2026-06-23
**状态:** 待实现

## 目标

Clash Verge 代理常出现超时/高延迟。需要一个后台监测系统，自动检测延迟，发现过高时自动测速并切换到延迟最低的节点。

## 环境

- **代理客户端:** Clash Verge Rev (mihomo 内核)
- **API:** `http://127.0.0.1:9097`，密钥 `set-your-secret`
- **当前订阅:** 小胡接口 (ikuuu.win)、赔钱机场 (pqjc.site)
- **系统:** Windows 11，Python 3.x

## 功能需求

### 1. 全局模式跟随
- 仅在 Clash 处于 `global` 模式时运行检测
- 切换为 rule/direct 等其他模式时自动暂停
- 切回 global 时恢复检测

### 2. 延迟监控
- 每 12 秒检测当前节点延迟
- 阈值：< 120ms 正常，>= 120ms 触发测速，>= 250ms 视为 dead

### 3. 自动测速
- 检测到高延迟后，拉取当前代理组内所有节点
- 逐个调用 Clash API 测速
- 过滤 dead 节点（> 250ms 或超时）

### 4. 自动切换
- 选择延迟最低的可用节点
- 通过 API 切换代理组选中节点
- 切换后继续监控，新节点慢了再切

### 5. 日志输出
- 时间戳 + 当前状态 + 延迟值
- 切换时输出：旧节点 → 新节点（延迟对比）

## 架构

### 文件

```
d:/桌面/梯子/
└── proxy-watchdog.py    # 单文件脚本
```

### 模块

```
proxy-watchdog.py
├── Config       — 阈值、间隔、API地址、密钥、测速URL
├── ClashAPI     — 封装 Clash REST API
│   ├── get_mode()           → str  # global/rule/direct
│   ├── get_current_delay()  → int  # ms, None=超时
│   ├── get_group_nodes()    → list[str]
│   ├── test_delay(name)     → int  # ms, None=超时
│   └── switch_proxy(group, name) → bool
├── Monitor      — 主循环
│   ├── loop()           # 12s 间隔主循环
│   └── should_run()     # 全局模式检查
└── Switcher      — 测速+切换
    ├── find_fastest()   # 测所有节点，返回最快
    └── do_switch()      # 执行切换
```

### 流程图

```
每 12 秒:
  check_mode()
    ├── 非 global → sleep 12s，继续
    └── global → 继续

  get_current_delay()
    ├── < 120ms → 正常，打印状态，sleep 12s
    └── >= 120ms 或 None → 触发 find_fastest()

  find_fastest():
    nodes = get_group_nodes()
    results = [test_delay(n) for n in nodes]
    candidates = [(n, d) for n, d in results if d is not None and d < 250]
    best = min(candidates, key=lambda x: x[1])
    
  do_switch(group, best)
  打印切换结果
  sleep 12s，继续监控
```

## API 参考

| 操作 | 方法 | 路径 | 说明 |
|------|------|------|------|
| 获取配置 | GET | `/configs` | 读取 mode 字段判断全局模式 |
| 获取代理组 | GET | `/group` | 获取所有代理组及节点列表 |
| 获取代理详情 | GET | `/proxies/{name}` | 含当前延迟历史 |
| 测试延迟 | GET | `/proxies/{name}/delay?url={url}&timeout={ms}` | 触发测速 |
| 切换代理 | PUT | `/proxies/{group}` | body: `{"name":"节点名"}` |

## 配置常量

```python
API_BASE = "http://127.0.0.1:9097"
API_SECRET = "set-your-secret"
CHECK_INTERVAL = 12          # 秒
SLOW_THRESHOLD = 120         # ms
DEAD_THRESHOLD = 250         # ms
TEST_URL = "https://www.gstatic.com/generate_204"
TEST_TIMEOUT = 5000          # ms
```

## 非功能需求

- **零依赖**（除 requests 外全部 stdlib，requests 如未安装则用 urllib 回退）
- **Ctrl+C 优雅退出**
- **API 调用失败不崩溃**，打印错误继续下一轮
- **测速失败节点标记为 dead**，不阻塞整体流程

## 边界情况

| 场景 | 处理 |
|------|------|
| API 不可达 | 打印错误，sleep 12s 重试 |
| 当前组无可用节点 | 打印警告，不切换，sleep 12s |
| 最快节点就是当前节点 | 不切换，打印 "当前已是最优" |
| 全局模式关闭中 | 跳过检测，打印状态 |
| 多个节点延迟相同 | 选第一个 |
| 测速 URL 不可达 | 节点标记为 dead |
