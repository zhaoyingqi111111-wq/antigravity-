# Antigravity Egress Monitor

这是一个用于检查 Antigravity 网络可用性的开源小工具，支持 macOS 和 Windows。

使用 VPN 时，浏览器显示的国家归属并不能直接说明 Antigravity 是否可以使用。这个项目会显示当前浏览器的 IPv4、IPv6 和 GeoIP 参考，同时通过本机 `agy` CLI 发起一次真实请求。

判断结果很简单。

- **CLI 可用** 表示当前模型请求成功。
- **地区限制** 表示服务端拒绝当前地区或网络。
- **状态未知** 表示请求超时、网络异常或状态服务没有启动。

页面里显示的 Japan、United States 等国家名称属于 GeoIP 参考。判断 Antigravity 是否可用时，请以“运行 CLI 实测”的结果为准。

这个工具只做检测，不会修改 VPN 节点，也不会上传日志原文。

## 目录结构

```text
macos/
  monitor.html
  status_service.py
  start.command
windows/
  monitor.html
  status_service.py
  start.bat
  start.ps1
```

## macOS

1. 进入 `macos` 文件夹。
2. 在该文件夹打开终端，运行 `zsh ./start.command`，并保持终端窗口打开。
3. 在浏览器中打开 `monitor.html`。
4. 点击“运行 CLI 实测”。

## Windows

1. 安装 Python 3，并确保 `agy` CLI 已安装和登录。
2. 进入 `windows` 文件夹。
3. 双击 `start.bat`，或在 PowerShell 中运行 `start.ps1`。
4. 在浏览器中打开 `monitor.html`。
5. 点击“运行 CLI 实测”。

Windows 版本会在 `%APPDATA%` 和 `%LOCALAPPDATA%` 下查找 Antigravity 的 `language_server.log`。也可以通过 `ANTIGRAVITY_LANGUAGE_SERVER_LOG` 环境变量指定日志路径。

## 隐私与安全扫描

运行工具无需填写 API key。页面请求公开的 IP 和 GeoIP 服务，状态服务在本机读取 Antigravity 日志，仅返回地区匹配结果和错误类别。点击“运行 CLI 实测”会通过现有的 `agy` 登录会话发送一条固定的测试提示。

## 要求

- macOS 或 Windows
- Python 3
- 已安装并登录 `agy` CLI
