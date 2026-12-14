import asyncio
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import EditMessageText
from aiogram.types import Update

from bot.media import Mode, Settings, options, progress, safe_error
from bot.routes import build_router, first_url
from bot.worker import Editor, Job, Latest, Worker


class Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Settings("123:test", frozenset({1, 2}), Path(tmp.name).resolve())
        self.bot = AsyncMock()
        self.worker = Worker(self.cfg, self.bot)

    def test_config(self):
        env = {"PATH": os.environ["PATH"], "BOT_TOKEN": self.cfg.token, "ALLOWED_USER_IDS": "1, 2",
               "DOWNLOAD_DIR": str(self.cfg.directory), "COOKIES_FROM_BROWSER": "safari"}
        with patch.dict(os.environ, env, clear=True), patch("bot.config.load_dotenv"):
            cfg = Settings.load()
            self.assertEqual(cfg.allowed, self.cfg.allowed)
            self.assertEqual(options(cfg, Mode.BEST)["cookiesfrombrowser"], ("safari",))
            for key, value in [("ALLOWED_USER_IDS", ""), ("ALLOWED_USER_IDS", "1,abc"),
                               ("EDIT_INTERVAL", "2.99"), ("QUEUE_SIZE", "0")]:
                with patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                    Settings.load()

    def test_urls_options(self):
        url = "https://www.youtube.com/watch?v=a&list=xyz&t=4"
        self.assertEqual(first_url(f"【标题】（{url}），分享"), url)
        self.assertEqual(first_url("(https://example.com/a(b))"), "https://example.com/a(b)")
        self.assertIsNone(first_url("file:///etc/hosts http://127.0.0.1/a http://localhost/test"))
        for mode in Mode:
            opts = options(self.cfg, mode)
            self.assertNotIn("cookiesfrombrowser", opts)
            self.assertEqual(opts["noplaylist"], mode != Mode.PLAYLIST)
            self.assertEqual(opts.get("playlist_items"), None if mode == Mode.PLAYLIST else "1")
        self.assertIn("height<=1080", options(self.cfg, Mode.HD)["format"])
        self.assertNotIn("secret", safe_error(ValueError("https://a.io/?token=secret"), self.cfg))

    def test_progress(self):
        text = progress({"downloaded_bytes": 452, "total_bytes": 1000,
                         "speed": 12.4 * 1024**2, "eta": 18})
        for value in ["45.2%", "12.4 MB/s", "00:18"]:
            self.assertIn(value, text)
        self.assertIn("已收", progress({}))

    async def test_clean(self):
        folder = self.cfg.temp / "best"
        folder.mkdir(parents=True)
        for name in ["a.part", "b.ytdl", "movie.mp4"]:
            (folder / name).touch()
        outside = self.cfg.directory / "other.part"
        outside.touch()
        (folder / "link.part").symlink_to(outside)
        self.worker.queue.put_nowait(Job("test", Mode.BEST, 1, 2))
        self.assertIn("空闲", await self.worker.clean())
        self.worker.queue.get_nowait()
        self.worker.queue.task_done()
        self.assertIn("清理 2", await self.worker.clean())
        self.assertTrue((folder / "movie.mp4").exists())
        self.assertTrue(outside.exists())

    async def test_routes(self):
        worker = AsyncMock()
        dp = Dispatcher()
        dp.include_router(build_router(self.cfg, worker))
        bot = Bot(self.cfg.token)
        self.addAsyncCleanup(bot.session.close)
        calls = AsyncMock(return_value=True)

        async def feed(uid, text, callback=False):
            user = {"id": uid, "first_name": "X", "is_bot": False}
            msg = {"message_id": 4, "date": 1650000000, "text": text, "from": user,
                   "chat": {"id": 77, "type": "private"}}
            event = {"callback_query": {"id": "q", "from": user, "message": msg,
                                        "data": text, "chat_instance": "77"}} if callback else {"message": msg}
            await dp.feed_update(bot, Update.model_validate({"update_id": 1, **event}))

        url = "https://example.org/v?a=2&list=abc"
        with patch.object(bot.session, "make_request", calls), patch("bot.routes.preview", return_value="预览"):
            for content in [url, "/status", "/clean", "/help", "/select " + url]:
                await feed(9, content)
            await feed(9, "get:unknown:best", True)
            calls.assert_not_awaited()
            self.assertFalse(worker.mock_calls)
            for text, mode in [(url, Mode.BEST), ("/audio " + url, Mode.AUDIO),
                               ("/playlist " + url, Mode.PLAYLIST)]:
                await feed(1, text)
                self.assertEqual(worker.enqueue.await_args.args[1:], (url, mode))
            await feed(1, "/select " + url)
            keyboard = calls.await_args.args[1].reply_markup.inline_keyboard
            self.assertEqual(len(keyboard), 4)
            data = keyboard[-1][0].callback_data
            self.assertNotIn(url, data)
            await feed(2, data, True)
            await feed(1, data, True)
            await feed(1, data, True)
            self.assertEqual(worker.enqueue.await_count, 4)
            self.assertEqual(worker.enqueue.await_args.args[1:], (url, Mode.SUBS))

    async def test_edit_throttle_and_floodwait(self):
        state = Latest()
        done = asyncio.Event()
        times = []
        loop = asyncio.get_running_loop()

        async def edit(**kwargs):
            times.append(loop.time())
            if len(times) == 1:
                raise TelegramRetryAfter(method=EditMessageText(**kwargs), message="wait", retry_after=3)
            if len(times) == 2:
                for i in range(10000):
                    state.write(str(i))
                state.write("完成")
                done.set()

        self.bot.edit_message_text.side_effect = edit
        editor = Editor(self.bot, 3.0)
        await asyncio.wait_for(editor.push(Job("url", Mode.BEST, 1, 1), state, done), 12)
        self.assertEqual(len(times), 3)
        self.assertGreaterEqual(times[1] - times[0], 3.49)
        self.assertGreaterEqual(times[2] - times[1], 2.99)
        self.assertEqual(self.bot.edit_message_text.await_args.kwargs["text"], "完成")

    async def test_queue_thread_and_recovery(self):
        main_thread = threading.get_ident()
        ids = []
        urls = []

        def mock_download(cfg, url, mode, report):
            ids.append(threading.get_ident())
            urls.append(url)
            report("下载中")
            if len(urls) == 1:
                raise ValueError("测试错误")
            return "成功"

        worker = Worker(replace(self.cfg, interval=0.03), self.bot)
        msg = AsyncMock()
        for n in [1, 2]:
            await worker.enqueue(msg, f"https://example.org/{n}", Mode.BEST)
        self.assertIn("前方排队 1 个", msg.answer.await_args.args[0])
        with patch("bot.worker.download", mock_download), self.assertLogs("bot.worker", level="ERROR"):
            task = asyncio.create_task(worker.run())
            try:
                await asyncio.wait_for(worker.queue.join(), 3)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(urls, ["https://example.org/1", "https://example.org/2"])
        self.assertNotIn(main_thread, ids)
        edits = [c.kwargs["text"] for c in self.bot.edit_message_text.await_args_list]
        self.assertTrue(any("测试错误" in s for s in edits))
        self.assertEqual(edits[-1], "成功")
