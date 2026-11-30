import asyncio
import logging
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from hatsune_miku_bot.bot_config.constants import DISCORD_MAX_FILE_SIZE

if TYPE_CHECKING:
    from yt_dlp import _Params
else:
    _Params = dict[str, Any]

logger = logging.getLogger(__name__)

file_size_limit = DISCORD_MAX_FILE_SIZE * 1024 * 1024
# TODO: better logging messages and follow exisiting logging format


def gen_gif_args(file: Path, fps: int) -> list[str]:
    return [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(file),
        "-vf",
        f"fps={fps},scale=480:-1:flags=lanczos,"
        "split[s0][s1];"
        "[s0]palettegen=stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle",
        str(file.with_suffix(".gif")),
    ]


def gen_img_args(file: Path) -> list[str]:
    return [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(file),
        "-vf",
        "split[s0][s1];"
        "[s0]palettegen=reserve_transparent=0[p];"
        "[s1][p]paletteuse",
        "-frames:v",
        "1",
        "-loop",
        "-1",
        str(file.with_suffix(".gif")),
    ]


fps_opts = [30, 24, 15, 12, 8]
picture_suffixes = {".jpg", ".jpeg", ".png", ".webp"}


async def polled_ffmpeg(file: Path, is_picture: bool) -> Path:
    gif_path = file.with_suffix(".gif")
    attempts = (
        [gen_img_args(file)]
        if is_picture
        else [gen_gif_args(file, fps) for fps in fps_opts]
    )
    for args in attempts:
        gif_path.unlink(missing_ok=True)
        proc = await asyncio.create_subprocess_exec(*args)
        too_large = False
        try:
            while proc.returncode is None:
                if (
                    gif_path.exists()
                    and gif_path.stat().st_size >= file_size_limit
                ):
                    too_large = True
                    proc.terminate()
                    break
                await asyncio.sleep(0.15)
            await proc.wait()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()
            raise

        if too_large or (
            gif_path.exists() and gif_path.stat().st_size >= file_size_limit
        ):
            logger.debug("GIF exceeded size limit: %s", gif_path.name)
            gif_path.unlink(missing_ok=True)
            continue
        if proc.returncode != 0 or not gif_path.exists():
            logger.error("FFmpeg exited with code %s", proc.returncode)
            raise DownloadError("FFmpeg conversion failed")
        return gif_path

    raise ValueError("GIF exceeded file size limit")


async def twitter_download(
    url: str, tmp_dir: str, convert_to_gif: bool = True
) -> list[discord.File]:
    options: _Params = {
        "paths": {
            "home": tmp_dir,
        },
        "outtmpl": "%(title)s.%(ext)s",
        "allowed_extractors": ["twitter", "end"],
        "quiet": True,
    }
    discord_files: list[discord.File] = []
    skipped_oversized = False
    with YoutubeDL(options) as ydl:
        await asyncio.to_thread(ydl.extract_info, url, download=True)
        files = list(Path(tmp_dir).iterdir())
        for f in files:
            if not f.is_file():
                continue
            try:
                file = (
                    await polled_ffmpeg(f, f.suffix.lower() in picture_suffixes)
                    if convert_to_gif and f.suffix.lower() != ".gif"
                    else f
                )
            except ValueError:
                skipped_oversized = True
                continue
            f_size = file.stat().st_size
            logger.debug(
                "File %s(size: %d) ready for upload",
                file.name,
                f_size,
            )
            if f_size >= file_size_limit:
                skipped_oversized = True
                continue
            discord_files.append(
                discord.File(
                    BytesIO(file.read_bytes()),
                    filename=file.name,
                )
            )
        if not bool(discord_files):
            if skipped_oversized:
                raise ValueError("All files exceeded the size limit")
            logger.error("Failed download")
            raise DownloadError("Failed")
    return discord_files
