"""此模块仅在线程池中访问 yt-dlp 和磁盘。"""
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
import re

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor
from yt_dlp.utils import sanitize_filename

from .config import Settings


class Mode(StrEnum):
    BEST = "best"
    HD = "hd"
    AUDIO = "audio"
    SUBS = "subs"
    PLAYLIST = "playlist"


LABELS = {
    Mode.BEST: "🎬 最高画质 MP4",
    Mode.HD: "📱 1080P 省流版",
    Mode.AUDIO: "🎵 仅音频 M4A",
    Mode.SUBS: "📝 附带下载字幕",
    Mode.PLAYLIST: "📚 播放列表 MP4",
}


def duration(seconds) -> str:
    if seconds is None:
        return "--:--"
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours:02}:" if hours else "") + f"{minutes:02}:{seconds:02}"


def size_text(n: int | float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
        n /= 1024
    raise AssertionError


def safe_error(exc: Exception, cfg: Settings) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).replace(cfg.token, "***")
    msg = re.sub(r"(?i)https?://\S+", "[链接]", msg)
    msg = re.sub(r"(?im)\b(cookie|authorization|token)\s*[:=].*", r"\1=***", msg)
    return " ".join(msg.split())[:550] or type(exc).__name__


def title(info: dict) -> str:
    return " ".join(str(info.get("title") or info.get("id") or "未知标题").split())[:180]


def progress(data: dict) -> str:
    info = data.get("info_dict") or {}
    total = data.get("total_bytes") or data.get("total_bytes_estimate")
    done = data.get("downloaded_bytes") or 0
    speed = data.get("speed")
    if total:
        pct = max(0, min(100, done * 100 / total))
        bar = "█" * int(pct / 10) + "░" * (10 - int(pct / 10))
        amount = f"{bar} {pct:.1f}%"
    else:
        amount = f"已收 {size_text(done)}"
    rate = f"{size_text(speed)}/s" if speed else "--"
    index = info.get("playlist_index")
    item = f"第 {index} 项 " if index else ""
    track = info.get("format_id")
    stream = f"（流 {str(track)[:40]}）" if track else ""
    return (f"⬇️ 正在下载：{item}《{title(info)}》{stream}\n"
            f"进度：{amount} | 速度：{rate} | 剩余：{duration(data.get('eta'))}")


class QuietLog:
    # yt-dlp 仍会抛出 DownloadError，避免将含签名参数的 URL 直接写到日志。
    def debug(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def options(cfg: Settings, mode: Mode) -> dict:
    opts = {
        "quiet": True, "noprogress": True, "logger": QuietLog(),
        "noplaylist": mode != Mode.PLAYLIST, "ignoreerrors": False,
        "socket_timeout": 25, "retries": 3, "fragment_retries": 3,
        "skip_unavailable_fragments": False, "overwrites": False,
        "windowsfilenames": True, "trim_file_name": 180,
        "outtmpl": "%(title)s [%(id)s].%(ext)s",
        "paths": {"home": str(cfg.temp / mode.value)},
        "format": "bestvideo+bestaudio/best",
        "merge_output_format": "mp4", "final_ext": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
    }
    if mode != Mode.PLAYLIST:
        # noplaylist 只在链接有单集和列表两种解释时生效。纯列表也限制为第一项。
        opts["playlist_items"] = "1"
    if cfg.browser:
        opts["cookiesfrombrowser"] = (cfg.browser,)
    if mode == Mode.HD:
        opts["format"] = "bestvideo[height<=1080]+bestaudio/best[height<=1080]"
    elif mode == Mode.AUDIO:
        opts.update(format="bestaudio/best", final_ext="m4a",
                    postprocessors=[{"key": "FFmpegExtractAudio",
                                     "preferredcodec": "m4a", "preferredquality": "256"}])
        del opts["merge_output_format"]
    elif mode == Mode.SUBS:
        opts.update(writesubtitles=True, writeautomaticsub=True,
                    subtitleslangs=list(cfg.languages), subtitlesformat="vtt/best")
    return opts


def preview(cfg: Settings, url: str) -> str:
    opts = options(cfg, Mode.BEST)
    opts.pop("format")
    opts.update(skip_download=True, ignore_no_formats_error=True)
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        while info and "entries" in info:
            info = next((e for e in info["entries"] if e), None)
        if not info:
            raise ValueError("没有可用的媒体条目")
        return f"《{title(info)}》\n时长：{duration(info.get('duration'))}\n请选择下载规格（10 分钟内有效）"


@dataclass(frozen=True)
class Saved:
    name: str
    path: Path
    size: int
    subtitles: int


def publish(source: Path, target: Path) -> None:
    # 独占创建目标名，保留已有文件。同一文件系统使用原子重命名。
    with target.open("xb"):
        pass
    try:
        source.replace(target)
    except OSError:
        target.unlink(missing_ok=True)
        raise


class PublishPP(PostProcessor):
    """在 after_move 阶段取得真实文件名，每个播放列表条目分别提交。"""
    def __init__(self, ydl, cfg: Settings, mode: Mode, saved: list[Saved]):
        super().__init__(ydl)
        self.cfg, self.mode, self.saved = cfg, mode, saved

    def run(self, info):
        src = Path(info["filepath"])
        expected = ".m4a" if self.mode == Mode.AUDIO else ".mp4"
        stage = self.cfg.temp / self.mode.value
        if src.resolve().parent != stage or src.suffix.lower() != expected:
            raise ValueError("输出路径或封装格式异常，请检查 ffmpeg 和媒体格式")
        size = src.stat().st_size
        if not size:
            raise ValueError("输出文件为空")
        folder = self.cfg.directory
        if self.cfg.by_uploader:
            name = info.get("uploader") or info.get("channel") or "未知上传者"
            name = sanitize_filename(str(name)).strip(" .")[:100] or "未知上传者"
            folder = folder / name
            if folder.is_symlink() or folder.resolve().parent != self.cfg.directory:
                raise ValueError("上传者目录异常")
            folder.mkdir(exist_ok=True)
        subs = []
        for entry in (info.get("requested_subtitles") or {}).values():
            if not entry.get("filepath"):
                continue
            file = Path(entry["filepath"])
            if file.is_file() and file.resolve().parent == stage and file.name.startswith(src.stem + "."):
                subs.append(file)
        # 同名任务保留旧版本，字幕沿用视频的编号。
        number = 1
        while True:
            stem = src.stem + (f" ({number})" if number > 1 else "")
            dest = folder / (stem + expected)
            targets = [folder / (stem + s.name[len(src.stem):]) for s in subs]
            if not any(p.exists() or p.is_symlink() for p in [dest, *targets]):
                break
            number += 1
        publish(src, dest)
        info["filepath"] = str(dest)
        self.saved.append(Saved(title(info), dest, size, len(subs)))
        for file, target in zip(subs, targets, strict=True):
            publish(file, target)
        return [], info


def download(cfg: Settings, url: str, mode: Mode, report: Callable[[str], None]) -> str:
    saved: list[Saved] = []
    stage = cfg.temp / mode.value
    if cfg.temp.is_symlink() or stage.is_symlink():
        raise ValueError("临时目录不可为符号链接")
    stage.mkdir(parents=True, exist_ok=True, mode=0o700)

    def on_download(data):
        if data["status"] == "downloading":
            report(progress(data))
        elif data["status"] == "finished":
            report("⚙️ 当前媒体流下载完毕，正在准备后处理…")

    def on_process(data):
        if data["status"] != "started":
            return
        label = {"Merger": "正在调用 ffmpeg 合并音视频流",
                 "ExtractAudio": "正在处理 M4A 音频",
                 "VideoRemuxer": "正在检查 MP4 封装",
                 "Publish": "正在保存到本地"}.get(data["postprocessor"])
        if label:
            report(f"⚙️ {label}…\n《{title(data['info_dict'])}》")

    opts = options(cfg, mode)
    opts.update(progress_hooks=[on_download], postprocessor_hooks=[on_process])
    try:
        with YoutubeDL(opts) as ydl:
            ydl.add_post_processor(PublishPP(ydl, cfg, mode, saved), when="after_move")
            info = ydl.extract_info(url, download=True)
            if not saved:
                raise ValueError("未能完成下载，请检查媒体可用性和选定的格式")
    except Exception as exc:
        if saved:
            raise RuntimeError(f"已保存 {len(saved)} 项，后续处理失败。"
                               f"最近文件：{saved[-1].path}\n{safe_error(exc, cfg)}") from exc
        raise
    if mode == Mode.PLAYLIST:
        name = title(info or {}) if info else saved[0].name
        return (f"✅ 播放列表下载完成！\n标题：《{name}》\n共 {len(saved)} 项，"
                f"大小：{size_text(sum(s.size for s in saved))}\n保存目录：{cfg.directory}\n"
                f"最后一项：{saved[-1].path}")
    result = saved[0]
    text = (f"✅ 下载完成！\n标题：《{result.name}》\n大小：{size_text(result.size)}\n"
            f"保存路径：{result.path}")
    if mode == Mode.SUBS:
        text += f"\n字幕：已保存 {result.subtitles} 份" if result.subtitles else "\n未找到匹配的字幕"
    return text


def clean_parts(cfg: Settings) -> tuple[int, int]:
    count = errors = 0
    if cfg.temp.is_symlink():
        raise ValueError("临时目录不可为符号链接")
    for path in cfg.temp.rglob("*"):
        if path.suffix not in (".part", ".ytdl") or path.is_symlink():
            continue
        try:
            if path.is_file() and path.resolve().is_relative_to(cfg.temp):
                path.unlink()
                count += 1
        except OSError:
            errors += 1
    return count, errors
