#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v brew >/dev/null; then
    print '请先从 https://brew.sh 安装 Homebrew，然后重新运行。'
    exit 1
fi
missing=()
for tool in python@3.12 ffmpeg deno; do
    if ! brew list --versions "$tool" >/dev/null 2>&1; then
        missing+=("$tool")
    fi
done
if (( ${#missing[@]} )); then
    brew install "${missing[@]}"
fi
if [[ ! -x .venv/bin/python ]]; then
    "$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
exec /bin/zsh ./启动机器人.command
