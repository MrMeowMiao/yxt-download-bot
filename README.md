# YxT 下载机器人

将媒体链接发给 Telegram 机器人，由已登录并保持唤醒的 Mac 直接下载到 `~/Yxt download`。Telegram 仅显示状态，不传输媒体文件。支持 Apple Silicon 和 Intel Mac。

## 在另一台 Mac 部署

1. 安装 [Homebrew](https://brew.sh/)。在仓库的 **Code → Download ZIP** 下载并解压。把项目文件夹移到准备长期保留的位置。启动后请勿移动它。
2. 如果沿用原机器人的 Token，先用 `/status` 确认旧 Mac 队列空闲，再按下节停用旧服务。同一个 Token 同时只运行一个长轮询进程。
3. 在 Finder 中右键项目文件夹，选择「新建位于文件夹位置的终端窗口」，执行以下命令。

```zsh
zsh ./安装到这台Mac.command
```

安装脚本会安装缺少的 Python 3.12、ffmpeg 和 Deno，建立项目虚拟环境并安装锁定的 Python 依赖。首次配置时在本机输入 [BotFather](https://t.me/BotFather) 提供的 Token 和自己的 Telegram 数字 ID。旧 Mac 项目目录内的 `.env` 包含这两项。启动程序会验证机器人并配置当前用户的登录自启。无需打开 Telegram 桌面端。

私聊机器人发送 `/status` 确认在线。登录自启时运行的程序位于当前项目文件夹，`deploy/` 中的 plist 是路径模板，启动脚本会自动填入实际目录。

## 迁移时停用旧 Mac 服务

只在需要停用的 Mac 上执行以下命令，保留配置和媒体文件。

```zsh
launchctl bootout "gui/$(id -u)/local.meow.tg-ytdlp"
mv -n "$HOME/Library/LaunchAgents/local.meow.tg-ytdlp.plist" "$HOME/Library/LaunchAgents/local.meow.tg-ytdlp.plist.disabled"
```

切回旧 Mac 时先停用另一台机器上的服务，再从旧项目目录运行 `zsh ./启动机器人.command`。

## 命令与配置

| 消息 | 功能 |
| --- | --- |
| 含链接的文本 | 取首个有效链接，保存最高画质 MP4，默认只处理一项 |
| `/audio 链接` | 提取 M4A 音频 |
| `/select 链接` | 选择最高画质、最高 1080P、音频或附带字幕 |
| `/playlist 链接` | 下载整个列表，先检查剩余磁盘空间 |
| `/status` | 查看当前任务与排队数量 |
| `/clean` | 空闲时清理下载残片 |
| `/help` | 查看帮助 |

所有可调参数见 [.env.example](.env.example)。只在本机的 `.env` 修改设置，待队列空闲后执行 `zsh ./启动机器人.command` 让配置生效。待处理队列和未点击的按钮不会跨重启保留。默认不读取浏览器 Cookie，仅在信任全部白名单用户时启用。不要把实际凭据、浏览器数据或日志提交到仓库。

## 本地测试

```zsh
.venv/bin/python -m unittest discover -s tests -v
```

常规测试使用模拟凭据，媒体集成测试只在配置了本机 `MEDIA_FIXTURES` 时启用。
