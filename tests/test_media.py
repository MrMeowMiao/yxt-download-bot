"""可选的真实 yt-dlp / ffmpeg 集成测试。仅访问本机 HTTP 测试服务器。"""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
from yt_dlp.extractor.common import InfoExtractor

from bot.media import Mode, Settings, download, preview


@unittest.skipUnless(os.getenv("MEDIA_FIXTURES"), "按 README 生成本地测试素材后启用")
class LocalMedia(unittest.TestCase):
    def test_real_files(self):
        root = Path(os.environ["MEDIA_FIXTURES"]).resolve()
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        staging = Path(scratch.name)
        for filename in ["sample.mp4", "sample.mkv", "video.mp4", "audio.m4a", "en.vtt"]:
            shutil.copyfile(root / filename, staging / filename)
        # 添加合法的 MP4 free box，验证超过 50 MiB 的真实 HTTP 传输。
        large = staging / "large.mp4"
        shutil.copyfile(staging / "sample.mp4", large)
        with large.open("ab") as handle:
            length = 52 * 1024 * 1024
            handle.write(length.to_bytes(4, "big") + b"free")
            handle.truncate(handle.tell() + length - 8)

        class Handler(SimpleHTTPRequestHandler):
            def copyfile(self, source, outputfile):
                try:
                    super().copyfile(source, outputfile)
                except (BrokenPipeError, ConnectionResetError):
                    # 预览只读文件头，客户端可以提前关闭连接。
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=staging))
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}/"
        with TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            cfg = Settings("fake", frozenset({1}), folder)
            states = []
            self.assertIn("sample", preview(cfg, base + "sample.mp4"))
            for mode, path in [(Mode.BEST, "sample.mp4"), (Mode.AUDIO, "sample.mp4"),
                               (Mode.BEST, "sample.mkv")]:
                self.assertIn("✅", download(cfg, base + path, mode, states.append))
            self.assertEqual(len(list(folder.glob("*.mp4"))), 2)
            self.assertEqual(len(list(folder.glob("*.m4a"))), 1)
            self.assertTrue(any("进度" in text for text in states))

            class LocalIE(InfoExtractor):
                _VALID_URL = r"local:(?P<id>.+)"

                def _real_extract(self, url):
                    item = self._match_id(url)
                    if item == "list":
                        return self.playlist_result([self.url_result("local:" + s)
                                                     for s in ("one", "two")], item, "本地列表")
                    return {
                        "id": item, "title": "测试/标题?", "duration": 2,
                        "formats": [
                            {"format_id": "v", "url": base + "video.mp4", "height": 240,
                             "vcodec": "h264", "acodec": "none"},
                            {"format_id": "a", "url": base + "audio.m4a",
                             "vcodec": "none", "acodec": "aac"}],
                        "subtitles": {"en": [{"url": base + "en.vtt", "ext": "vtt"}]},
                    }

            class LocalYDL(YoutubeDL):
                def __init__(self, opts):
                    super().__init__(opts, auto_init=False)
                    self.add_info_extractor(LocalIE())

            with patch("bot.media.YoutubeDL", LocalYDL):
                self.assertIn("00:02", preview(cfg, "local:one"))
                self.assertIn("1 份", download(cfg, "local:sub", Mode.SUBS, states.append))
                self.assertTrue(any("合并音视频" in s for s in states))
                self.assertEqual(len(list(folder.glob("*.vtt"))), 1)
                download(cfg, "local:list", Mode.HD, states.append)
                self.assertEqual(len(list(folder.glob("*.mp4"))), 4)
                self.assertIn("共 2 项", download(cfg, "local:list", Mode.PLAYLIST, states.append))
                self.assertEqual(len(list(folder.glob("*.mp4"))), 6)
                self.assertTrue(all(p.stat().st_size > 0 for p in folder.glob("*.mp4")))

            check = FFmpegPostProcessor()
            for path in folder.glob("*.mp4"):
                streams = check.get_metadata_object(str(path))["streams"]
                self.assertEqual({s["codec_type"] for s in streams}, {"video", "audio"})
            path = next(folder.glob("*.m4a"))
            meta = check.get_metadata_object(str(path))
            self.assertEqual([s["codec_type"] for s in meta["streams"]], ["audio"])
            self.assertIn("✅", download(cfg, base + "large.mp4", Mode.BEST, states.append))
            saved = next(folder.glob("large*.mp4"))
            self.assertEqual(large.stat().st_size, saved.stat().st_size)
