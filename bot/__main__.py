import asyncio
import fcntl
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

from .config import Settings
from .routes import build_router
from .worker import Worker


async def serve(cfg: Settings):
    async with Bot(cfg.token, default=DefaultBotProperties(link_preview_is_disabled=True)) as bot:
        dispatcher = Dispatcher()
        worker = Worker(cfg, bot)
        dispatcher.include_router(build_router(cfg, worker))
        await bot.delete_webhook(drop_pending_updates=False)
        consumer = asyncio.create_task(worker.run(), name="downloads")
        try:
            await dispatcher.start_polling(
                bot, allowed_updates=dispatcher.resolve_used_update_types(),
                close_bot_session=False, polling_timeout=30, tasks_concurrency_limit=32,
            )
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)


def main():
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    try:
        cfg = Settings.load()
        with (cfg.temp / ".worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit("此下载目录已有机器人运行，请勿重复启动。") from None
            asyncio.run(serve(cfg))
    except (ValueError, OSError) as exc:
        raise SystemExit(f"启动失败：{exc}") from None
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
