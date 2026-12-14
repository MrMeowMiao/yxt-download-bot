"""Telegram 消息、命令和一次性选项。"""
import asyncio
from dataclasses import dataclass
from contextlib import suppress
import ipaddress
import re
import secrets
import time
from urllib.parse import urlsplit

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, Filter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .media import LABELS, Mode, Settings, preview, safe_error
from .worker import Worker

HELP = """发一条含 HTTP(S) 链接的消息即可保存最高画质 MP4 到 Mac，每条取首个有效链接。
/audio 链接 — 提取 M4A
/select 链接 — 选择质量、音频或字幕
/playlist 链接 — 下载整个列表，请先检查磁盘空间
/status — 当前进度和排队数量
/clean — 空闲时清理机器人残片
请只下载有权保存的内容。"""
URL = re.compile(r"""https?://[^\s<>"'‘’“”【】「」《》，。！？；、（）\u200b]+""", re.I)


def first_url(text: str) -> str | None:
    for found in URL.finditer(text):
        value = found.group().rstrip(".,!?;:…")
        for left, right in (("(", ")"), ("[", "]"), ("{", "}")):
            while value.endswith(right) and value.count(right) > value.count(left):
                value = value[:-1]
        try:
            parsed = urlsplit(value)
            host = (parsed.hostname or "").rstrip(".").lower()
            if not host or parsed.username is not None or "\\" in parsed.netloc:
                continue
            if parsed.port == 0 or host == "localhost" or host.endswith((".local", ".localhost")):
                continue
            try:
                address = ipaddress.ip_address(host)
            except ValueError:
                if "." not in host:
                    continue
            else:
                if not address.is_global:
                    continue
        except ValueError:
            continue
        return value
    return None


class Allowed(Filter):
    def __init__(self, users: frozenset[int]):
        self.users = users

    async def __call__(self, event: Message | CallbackQuery) -> bool:
        return bool(event.from_user and event.from_user.id in self.users)


@dataclass(frozen=True)
class Choice:
    owner: int
    chat: int
    url: str
    expires: float


def build_router(cfg: Settings, worker: Worker) -> Router:
    router = Router()
    router.message.filter(Allowed(cfg.allowed))
    router.callback_query.filter(Allowed(cfg.allowed))
    choices: dict[str, Choice] = {}
    slots = asyncio.Semaphore(2)

    @router.message(Command("start", "help"))
    async def help_text(msg: Message):
        await msg.answer(HELP)

    @router.message(Command("status"))
    async def status(msg: Message):
        await msg.answer(worker.status())

    @router.message(Command("clean"))
    async def clean(msg: Message):
        await msg.answer(await worker.clean())

    @router.message(Command("audio", "playlist", "select"))
    async def request(msg: Message, command: CommandObject):
        url = first_url(command.args or "")
        if not url:
            await msg.answer(f"用法：/{command.command} <HTTP 或 HTTPS 链接>")
            return
        if command.command != "select":
            mode = Mode.AUDIO if command.command == "audio" else Mode.PLAYLIST
            await worker.enqueue(msg, url, mode)
            return
        if slots.locked():
            await msg.answer("有两个链接正在解析，请稍后重试。")
            return
        async with slots:
            try:
                summary = await asyncio.to_thread(preview, cfg, url)
            except Exception as exc:
                await msg.answer(f"❌ 解析失败：{safe_error(exc, cfg)}")
                return
        now = time.monotonic()
        for key in list(choices):
            if choices[key].expires <= now:
                choices.pop(key)
        if len(choices) >= 128:
            choices.pop(next(iter(choices)))
        key = secrets.token_urlsafe(12)
        choices[key] = Choice(msg.from_user.id, msg.chat.id, url, now + 600)
        buttons = [[InlineKeyboardButton(text=LABELS[m], callback_data=f"get:{key}:{m.value}")]
                   for m in (Mode.BEST, Mode.HD, Mode.AUDIO, Mode.SUBS)]
        await msg.answer(summary, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

    @router.callback_query(F.data.startswith("get:"))
    async def selected(query: CallbackQuery):
        parts = query.data.split(":")
        entry = choices.get(parts[1])
        if (len(parts) != 3 or not entry or entry.expires <= time.monotonic()
                or not isinstance(query.message, Message)
                or query.message.chat.id != entry.chat or query.from_user.id != entry.owner
                or parts[2] not in {"best", "hd", "audio", "subs"}):
            await query.answer("此按钮已失效或不属于你，请重新 /select。", show_alert=True)
            return
        # 在第一次 await 前消费凭据，重复点击不能重复入队。
        choices.pop(parts[1])
        with suppress(TelegramAPIError):
            await query.answer()
        await worker.enqueue(query.message, entry.url, Mode(parts[2]))
        with suppress(TelegramAPIError):
            await query.message.edit_reply_markup(reply_markup=None)

    @router.message()
    async def plain(msg: Message):
        text = (msg.text or msg.caption or "").strip()
        if text.startswith("/"):
            return
        url = first_url(text)
        if url:
            await worker.enqueue(msg, url, Mode.BEST)

    return router
