"""供双击启动脚本使用。只在本地收集缺失的凭据并生成用户级 LaunchAgent。"""
import asyncio
from getpass import getpass
import os
from pathlib import Path
import plistlib
import shutil

from aiogram import Bot
from dotenv import dotenv_values, set_key

from .config import ROOT, Settings


async def identify(cfg: Settings) -> str:
    async with Bot(cfg.token) as bot:
        me = await bot.get_me()
        return me.username or str(me.id)


def main():
    os.umask(0o077)
    env = ROOT / ".env"
    if not env.exists():
        shutil.copyfile(ROOT / ".env.example", env)
    env.chmod(0o600)
    values = dotenv_values(env, interpolate=False)
    for name in ("BOT_TOKEN", "ALLOWED_USER_IDS"):
        value = (values.get(name) or "").strip()
        if not value:
            value = (getpass("粘贴 BotFather Token（输入不显示），然后回车：")
                     if name == "BOT_TOKEN" else input("输入自己的 Telegram 数字 ID（多人用英文逗号）："))
            value = value.strip()
            if not value:
                raise SystemExit(f"{name} 未填写，未加载服务。")
            set_key(env, name, value)
        os.environ[name] = value
    try:
        cfg = Settings.load()
        username = asyncio.run(identify(cfg))
    except (ValueError, OSError) as exc:
        raise SystemExit(f"配置错误，请修改 {env} 后重试。{exc}") from None
    except Exception as exc:
        raise SystemExit(f"无法验证机器人（{type(exc).__name__}），请检查 .env 和网络。") from None
    print(f"已验证 @{username}，媒体目录为 {cfg.directory}")
    (ROOT / "logs").mkdir(exist_ok=True)
    label = "local.meow.tg-ytdlp"
    sample = ROOT / "deploy" / f"{label}.plist"
    data = plistlib.loads(sample.read_bytes())
    data["ProgramArguments"][0] = str(ROOT / ".venv/bin/python")
    data["WorkingDirectory"] = str(ROOT)
    data["StandardOutPath"] = str(ROOT / "logs/out.log")
    data["StandardErrorPath"] = str(ROOT / "logs/error.log")
    agents = Path.home() / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    dest = agents / sample.name
    if dest.exists():
        previous = plistlib.loads(dest.read_bytes())
        if previous.get("WorkingDirectory") != str(ROOT):
            raise SystemExit(f"已有另一目录使用此服务名，未覆盖 {dest}")
    dest.write_bytes(plistlib.dumps(data))
    dest.chmod(0o600)


if __name__ == "__main__":
    main()
