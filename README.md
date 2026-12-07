# Proxy Watchdog

Windows 上的 Clash Verge 节点自动切换工具。桌面窗口显示当前节点、延迟、测速进度和切换原因。

## 界面预览

![监控窗口显示当前节点新加坡 A、79 ms 延迟、启停按钮和切换记录](docs/images/watchdog-dashboard.png)

截图使用模拟节点。日本 A 测得 **96 ms**，同批复测发现新加坡 A 更快，监控随即切到 **79 ms**。绿色加粗的日志表示切换已完成。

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

- **最低实测延迟优先。** 所有地区使用同一套规则。当前节点低于 120 ms，或本批节点都高于 120 ms 时，也会切到确认更快的节点。
- **持续分批轮测。** 常规检查目标间隔为 5 秒。每轮测当前节点及最多 3 个候选，同时最多发出 3 个测速请求。历史记录用来安排测试顺序，轮测队列会覆盖全组。
- **复测后切换。** 当前节点多次采样，候选的两次测量均须更快。延迟相同保留当前节点。当前超时时，选择本批通过复测的最快候选。如果本批候选均不可用，继续轮测。
- 点击 **停止监控** 结束自动切换。详细记录也保存在 `proxy-watchdog.log`。

### 持续寻找更快节点

![切换日志记录日本 A 从 96 ms 切到新加坡 A 的 79 ms，之后切到香港 A 的 68 ms](docs/images/watchdog-switch-log.png)

后续轮测发现香港 A 降到 **68 ms**，监控继续切换。每条切换日志都会记录前后节点的实测延迟与改善幅度。

## 命令行

关闭窗口中的监控后，可在终端预演一轮。

```powershell
py -3 proxy-watchdog.py --once --dry-run --console
```

也可以双击 `proxy-watchdog.bat` 来启动后台监控，使用同一套切换规则。
