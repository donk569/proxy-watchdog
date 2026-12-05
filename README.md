# Proxy Watchdog

Windows 上的 Clash Verge 节点自动切换工具。桌面窗口显示当前节点、延迟、测速进度和切换原因。

## 界面预览

![监控窗口显示当前节点新加坡 A、79 ms 延迟、启停按钮和切换记录](docs/images/watchdog-dashboard.png)

截图使用模拟节点。日本 A 的延迟升至 **246 ms** 后，监控优先复测 3 个候选，随后切到 **79 ms** 的新加坡 A。绿色加粗的日志表示切换已完成。

## 安装和启动

1. 安装 Python 3.10 或更新版本，包含 Tkinter。启动 Clash Verge 并启用本机控制器。
2. 在项目目录安装依赖。

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

3. 在项目目录创建 `proxy-watchdog.secret`，写入 Clash Verge 控制器密钥。也可通过环境变量 `CLASH_API_SECRET` 提供密钥。默认控制器地址为 `http://127.0.0.1:9097`，地址不同时请设置 `CLASH_API_BASE`。
4. 双击 `proxy-watchdog-ui.pyw` 后点击 **开启监控**。可为该文件创建 Windows 桌面快捷方式。也可以从 PowerShell 打开窗口。

   ```powershell
   py -3 proxy-watchdog-ui.pyw
   ```

## 切换规则

- 常规检查目标间隔为 5 秒。当前节点超过 120 ms 或超时后，按最近测速记录优先检查 3 个候选。复测达标后立即切换。
- 没有达标候选时，可先切到至少快 40 ms 的节点，再分批寻找更低延迟。当前节点完全超时时，只要有可用候选就可先切换。
- 使用非日本节点时轮测日本节点，发现日本节点复测低于 120 ms 后切回。
- 点击 **停止监控** 结束自动切换。详细记录也保存在 `proxy-watchdog.log`。

### 切回日本节点

![切换日志记录日本 A 回退到新加坡 A，随后切回延迟为 108 ms 的日本 B](docs/images/watchdog-switch-log.png)

轮测发现日本 B 的延迟已降到 **108 ms**，低于 120 ms，监控按日本优先规则切回。日志保留了切换原因以及前后节点的实测延迟。

## 命令行

关闭窗口中的监控后，可在终端预演一轮。

```powershell
py -3 proxy-watchdog.py --once --dry-run --console
```

也可以双击 `proxy-watchdog.bat` 来启动后台监控，使用同一套切换规则。
