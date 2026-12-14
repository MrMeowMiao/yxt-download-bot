from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import shutil

from aiogram.utils.token import TokenValidationError, validate_token
from dotenv import load_dotenv
from yt_dlp.cookies import SUPPORTED_BROWSERS

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True, slots=True)
class Settings:
    token: str = field(repr=False)
    allowed: frozenset[int]
    directory: Path
    by_uploader: bool = False
    browser: str = ""
    languages: tuple[str, ...] = ("zh.*", "en", "ja")
    queue_size: int = 20
    interval: float = 3.5

    @property
    def temp(self) -> Path:
        return self.directory / ".tg-ytdlp-tmp"

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(ROOT / ".env", interpolate=False)
        token = os.getenv("BOT_TOKEN", "").strip()
        try:
            validate_token(token)
        except TokenValidationError:
            raise ValueError("请在 .env 设置有效的 BOT_TOKEN") from None
        ids = [s.strip() for s in os.getenv("ALLOWED_USER_IDS", "").split(",")]
        if not all(re.fullmatch(r"[1-9][0-9]{0,18}", s) for s in ids):
            raise ValueError("ALLOWED_USER_IDS 必须是英文逗号分隔的正整数")
        raw = os.getenv("DOWNLOAD_DIR", "~/Yxt download").strip()
        if not raw:
            raise ValueError("DOWNLOAD_DIR 不能为空")
        folder = (ROOT / Path(raw).expanduser()).resolve()
        by = os.getenv("BY_UPLOADER", "false").strip().lower()
        if by not in {"true", "false"}:
            raise ValueError("BY_UPLOADER 只能填 true 或 false")
        browser = os.getenv("COOKIES_FROM_BROWSER", "").strip().lower()
        if browser and browser not in SUPPORTED_BROWSERS:
            raise ValueError(f"不支持此浏览器，可选 {', '.join(sorted(SUPPORTED_BROWSERS))}")
        languages = tuple(s.strip() for s in os.getenv("SUBTITLE_LANGS", "zh.*,en,ja").split(","))
        if not all(languages):
            raise ValueError("SUBTITLE_LANGS 不能有空项")
        try:
            for language in languages:
                re.compile(language.removeprefix("-"))
        except re.error as exc:
            raise ValueError(f"SUBTITLE_LANGS 表达式无效，{exc}") from None
        size = int(os.getenv("QUEUE_SIZE", "20"))
        interval = float(os.getenv("EDIT_INTERVAL", "3.5"))
        if not 1 <= size <= 100 or not 3 <= interval <= 4:
            raise ValueError("QUEUE_SIZE 应为 1 至 100，EDIT_INTERVAL 应为 3 至 4")
        for name in ("ffmpeg", "ffprobe"):
            if not shutil.which(name):
                raise ValueError(f"找不到 {name}，请安装 ffmpeg 并检查 PATH")
        folder.mkdir(parents=True, exist_ok=True)
        settings = cls(token, frozenset(map(int, ids)), folder, by == "true",
                       browser, languages, size, interval)
        if settings.temp.is_symlink():
            raise ValueError("临时目录不可为符号链接")
        settings.temp.mkdir(mode=0o700, exist_ok=True)
        return settings
