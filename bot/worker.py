"""单个 FIFO 下载消费者。多个同步 hook 只写入最新状态，绝不调用 Telegram。"""
import asyncio
from dataclasses import dataclass
import logging
import threading
from urllib.parse import urlsplit

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter, TelegramNetworkError
from aiogram.types import Message

from .media import LABELS, Mode, Settings, clean_parts, download, safe_error

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Job:
    url: str
    mode: Mode
    chat_id: int
    message_id: int


class Latest:
    def __init__(self):
        self._lock = threading.Lock()
        self._text = "🔍 正在解析媒体信息…"

    def write(self, text: str) -> None:
        with self._lock:
            self._text = text

    def read(self) -> str:
        with self._lock:
            return self._text


class Editor:
    """只由一个队列消费者调用。以单调时钟计算间隔，失败和最终编辑也计时。"""
    def __init__(self, bot: Bot, interval: float):
        self.bot = bot
        self.interval = interval
        self.next_edit = 0.0

    async def push(self, job: Job, state: Latest, done: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        last = None
        retries = 0
        while True:
            await asyncio.sleep(max(0, self.next_edit - loop.time()))
            final = done.is_set()
            text = state.read()[:2000]
            if text == last:
                if final:
                    return
                try:
                    await asyncio.wait_for(done.wait(), self.interval)
                except TimeoutError:
                    pass
                continue
            try:
                await self.bot.edit_message_text(chat_id=job.chat_id,
                                                 message_id=job.message_id, text=text)
                last = text
                retries = 0
            except TelegramRetryAfter as exc:
                self.next_edit = loop.time() + max(self.interval, exc.retry_after + 0.5)
                retries += 1
                if retries <= 3:
                    continue
                log.warning("Telegram 连续限流，停止编辑本条消息")
                return
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    last = text
                else:
                    log.warning("无法编辑状态消息，下载继续")
                    return
            except TelegramNetworkError:
                retries += 1
                if retries <= 3:
                    continue
                log.warning("Telegram 网络异常，停止编辑本条消息")
                return
            except Exception as exc:
                log.warning("编辑失败，下载继续 (%s)", type(exc).__name__)
                return
            finally:
                self.next_edit = max(self.next_edit, loop.time() + self.interval)
            if final:
                return


class Worker:
    def __init__(self, cfg: Settings, bot: Bot):
        self.cfg = cfg
        self.queue: asyncio.Queue[Job] = asyncio.Queue(cfg.queue_size)
        self.guard = asyncio.Lock()
        self.editor = Editor(bot, cfg.interval)
        self.current: tuple[Job, Latest] | None = None

    async def enqueue(self, msg: Message, url: str, mode: Mode) -> None:
        async with self.guard:
            if self.queue.full():
                await msg.answer("队列已满，请稍后重试。")
                return
            ahead = self.queue.qsize() + int(self.current is not None)
            reply = await msg.answer(f"⏳ 已加入下载队列（前方排队 {ahead} 个）…\n{LABELS[mode]}")
            self.queue.put_nowait(Job(url, mode, reply.chat.id, reply.message_id))

    def status(self) -> str:
        if self.current:
            job, state = self.current
            current = f"{LABELS[job.mode]} · {urlsplit(job.url).hostname}\n{state.read()}"
        else:
            current = "空闲"
        return f"当前任务：{current}\n等待队列：{self.queue.qsize()} / {self.cfg.queue_size}"

    async def clean(self) -> str:
        async with self.guard:
            if self.current or not self.queue.empty():
                return "有任务进行中或排队中，请待队列空闲再清理。"
            try:
                count, errors = await asyncio.to_thread(clean_parts, self.cfg)
            except Exception as exc:
                return f"清理失败：{safe_error(exc, self.cfg)}"
            return f"已清理 {count} 个临时文件，失败 {errors} 个。"

    async def run(self) -> None:
        while True:
            job = await self.queue.get()
            state = Latest()
            self.current = (job, state)
            done = asyncio.Event()
            editor = asyncio.create_task(self.editor.push(job, state, done))
            try:
                try:
                    result = await asyncio.to_thread(download, self.cfg, job.url, job.mode, state.write)
                except Exception as exc:
                    result = f"❌ 下载失败：{safe_error(exc, self.cfg)}"
                    log.error("下载失败 (%s)", type(exc).__name__)
                state.write(result)
                done.set()
                await editor
            except Exception as exc:
                log.error("任务状态处理异常 (%s)", type(exc).__name__)
            finally:
                if not editor.done():
                    editor.cancel()
                    await asyncio.gather(editor, return_exceptions=True)
                self.current = None
                self.queue.task_done()
