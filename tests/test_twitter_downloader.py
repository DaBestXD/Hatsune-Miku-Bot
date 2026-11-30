import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import hatsune_miku_bot.ffmpreg.twitter_downloader as downloader


class TwitterDownloaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_picture_uploads_unchanged_when_conversion_is_off(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            picture = Path(tmp_dir) / "picture.jpg"
            picture.write_bytes(b"picture")
            with (
                patch.object(downloader, "YoutubeDL"),
                patch.object(
                    downloader.asyncio, "create_subprocess_exec"
                ) as ffmpeg,
            ):
                files = await downloader.twitter_download(
                    "https://x.com/example/status/1",
                    tmp_dir,
                    convert_to_gif=False,
                )

            ffmpeg.assert_not_called()
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].filename, "picture.jpg")
            self.assertEqual(files[0].fp.read(), b"picture")
            files[0].close()

    async def test_picture_uses_image_gif_args_when_conversion_is_on(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            picture = Path(tmp_dir) / "picture.png"
            picture.write_bytes(b"picture")

            async def fake_ffmpeg(*args: str) -> SimpleNamespace:
                Path(args[-1]).write_bytes(b"GIF89a")
                return SimpleNamespace(
                    returncode=0,
                    wait=AsyncMock(return_value=0),
                    terminate=Mock(),
                )

            with (
                patch.object(downloader, "YoutubeDL"),
                patch.object(
                    downloader.asyncio,
                    "create_subprocess_exec",
                    side_effect=fake_ffmpeg,
                ) as ffmpeg,
            ):
                files = await downloader.twitter_download(
                    "https://x.com/example/status/1", tmp_dir
                )

            self.assertEqual(ffmpeg.await_count, 1)
            call = ffmpeg.await_args
            assert call is not None
            self.assertEqual(list(call.args), downloader.gen_img_args(picture))
            self.assertEqual(files[0].filename, "picture.gif")
            self.assertEqual(files[0].fp.read(), b"GIF89a")
            files[0].close()

    async def test_polling_checks_gif_and_preserves_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            source = Path(tmp_dir) / "video.mp4"
            source.write_bytes(b"video")
            process = SimpleNamespace(
                returncode=None,
                wait=AsyncMock(return_value=-15),
            )

            def terminate() -> None:
                process.returncode = -15

            process.terminate = terminate

            async def fake_ffmpeg(*args: str) -> SimpleNamespace:
                Path(args[-1]).write_bytes(b"GIF89a-too-large")
                return process

            with (
                patch.object(downloader, "file_size_limit", 10),
                patch.object(downloader, "fps_opts", [12]),
                patch.object(
                    downloader.asyncio,
                    "create_subprocess_exec",
                    side_effect=fake_ffmpeg,
                ),
                self.assertRaises(ValueError),
            ):
                await downloader.polled_ffmpeg(source, is_picture=False)

            self.assertTrue(source.exists())
            self.assertFalse(source.with_suffix(".gif").exists())
            process.wait.assert_awaited_once_with()
