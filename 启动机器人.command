#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
if [[ ! -x .venv/bin/python ]]; then
  print "请先按 README 安装虚拟环境及依赖。"
  exit 1
fi
.venv/bin/python -m bot.setup
label=local.meow.tg-ytdlp
domain="gui/$(id -u)"
agent="$HOME/Library/LaunchAgents/$label.plist"
/usr/bin/plutil -lint "$agent"
if /bin/launchctl print "$domain/$label" >/dev/null 2>&1; then
  /bin/launchctl bootout "$domain/$label"
fi
/bin/launchctl bootstrap "$domain" "$agent"
print "已加载登录自启服务。请在 Telegram 私聊机器人发送 /status 验证。"
print "错误日志位于 $PWD/logs/error.log"
