from __future__ import annotations

import asyncio
import io
import unittest
from types import SimpleNamespace
from typing import Any, override
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

import aiosqlite

import hatsune_miku_bot.audio.audio_resolver as resolver_module
import hatsune_miku_bot.audio.guild_state_controller as controller_module
import hatsune_miku_bot.audio.song_cache as song_cache_module
from hatsune_miku_bot.audio.guild_state_controller import (
    Event,
    GuildStateController,
    SongMods,
)
from hatsune_miku_bot.audio.song_cache import CachedSong, SourceState
from hatsune_miku_bot.audio.song_playlist_classes import Playlist, Song
from hatsune_miku_bot.db_logging.db_main import (
    PlaylistSongRemovalResult,
    PlaylistSongRemovalStatus,
)
from tests.helpers import module_proxy


def as_any(value: object) -> Any:
    return value


def make_song(title: str, url: str) -> Song:
    return Song(title, url, "https://image.test/song.jpg", "180", "10")


def make_controller() -> GuildStateController:
    bot = as_any(SimpleNamespace(loop=asyncio.get_running_loop()))
    db_logic = as_any(
        SimpleNamespace(
            add_song_to_playlist=AsyncMock(),
            create_custom_playlist=AsyncMock(),
            delete_custom_playlist=AsyncMock(),
            get_playlist_songs=AsyncMock(return_value=[]),
            insert_song_playback=AsyncMock(),
            rank_song_per_guild=AsyncMock(return_value=[]),
            remove_song_from_playlist=AsyncMock(),
        )
    )
    return GuildStateController(bot, 42, db_logic)


class FakeTextChannel:
    def __init__(self) -> None:
        self.send = AsyncMock()


def reply_author(reply_mock: AsyncMock) -> str:
    reply_call = reply_mock.await_args
    assert reply_call is not None
    embed = as_any(reply_call.kwargs["embed"])
    author_name = embed.author.name
    assert isinstance(author_name, str)
    return author_name


class CustomPlaylistTests(unittest.IsolatedAsyncioTestCase):
    async def test_add_song_to_custom_playlist_replies_on_success(self) -> None:
        controller = make_controller()
        interaction = as_any(object())
        song = make_song("Melt", "https://song.test/melt")
        as_any(controller.db_logic).add_song_to_playlist.return_value = True

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.add_song_to_custom_playlist(
                interaction,
                "Miku Mix",
                song,
            )

        as_any(
            controller.db_logic
        ).add_song_to_playlist.assert_awaited_once_with(
            interaction,
            "Miku Mix",
            song,
        )
        reply_call = reply_mock.await_args
        assert reply_call is not None
        embed = reply_call.kwargs["embed"]
        self.assertEqual(
            embed.author.name,
            "Added to custom playlist: Miku Mix",
        )

    async def test_add_song_to_custom_playlist_replies_on_conflict(
        self,
    ) -> None:
        controller = make_controller()
        interaction = as_any(object())
        song = make_song("Melt", "https://song.test/melt")
        as_any(controller.db_logic).add_song_to_playlist.return_value = False

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.add_song_to_custom_playlist(
                interaction,
                "Miku Mix",
                song,
            )

        reply_call = reply_mock.await_args
        assert reply_call is not None
        embed = reply_call.kwargs["embed"]
        self.assertEqual(
            embed.author.name,
            "Failed to add to custom playlist: Miku Mix",
        )

    async def test_add_song_to_custom_playlist_replies_on_db_error(
        self,
    ) -> None:
        controller = make_controller()
        interaction = as_any(object())
        song = make_song("Melt", "https://song.test/melt")
        as_any(
            controller.db_logic
        ).add_song_to_playlist.side_effect = aiosqlite.OperationalError(
            "database unavailable"
        )

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.add_song_to_custom_playlist(
                interaction,
                "Miku Mix",
                song,
            )

        reply_call = reply_mock.await_args
        assert reply_call is not None
        embed = reply_call.kwargs["embed"]
        self.assertEqual(
            embed.author.name,
            "Error occurred adding song to playlist, try again!",
        )

    async def test_remove_song_from_custom_playlist_replies_on_success(
        self,
    ) -> None:
        controller = make_controller()
        interaction = as_any(object())
        webpage_url = "https://song.test/melt"
        as_any(
            controller.db_logic
        ).remove_song_from_playlist.return_value = PlaylistSongRemovalResult(
            PlaylistSongRemovalStatus.REMOVED,
            "Melt",
        )

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.remove_song_from_custom_playlist(
                interaction,
                "Miku Mix",
                webpage_url,
            )

        as_any(
            controller.db_logic
        ).remove_song_from_playlist.assert_awaited_once_with(
            interaction,
            "Miku Mix",
            webpage_url,
        )
        self.assertEqual(
            reply_author(reply_mock),
            "Removed Melt from Miku Mix!",
        )

    async def test_remove_song_from_custom_playlist_replies_when_missing(
        self,
    ) -> None:
        controller = make_controller()
        interaction = as_any(object())
        webpage_url = "https://song.test/melt"
        as_any(
            controller.db_logic
        ).remove_song_from_playlist.return_value = PlaylistSongRemovalResult(
            PlaylistSongRemovalStatus.NOT_FOUND
        )

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.remove_song_from_custom_playlist(
                interaction,
                "Miku Mix",
                webpage_url,
            )

        self.assertEqual(
            reply_author(reply_mock),
            "Song was not found in Miku Mix!",
        )

    async def test_remove_song_replies_when_title_is_ambiguous(
        self,
    ) -> None:
        controller = make_controller()
        interaction = as_any(object())
        as_any(
            controller.db_logic
        ).remove_song_from_playlist.return_value = PlaylistSongRemovalResult(
            PlaylistSongRemovalStatus.AMBIGUOUS_TITLE
        )

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            result = await controller.remove_song_from_custom_playlist(
                interaction,
                "Miku Mix",
                "Melt",
            )

        self.assertIsNone(result)
        self.assertEqual(
            reply_author(reply_mock),
            "Multiple songs named Melt were found in Miku Mix. Select an "
            "autocomplete option or enter the song URL.",
        )

    async def test_delete_custom_playlist_replies_on_success(self) -> None:
        controller = make_controller()
        interaction = as_any(object())
        as_any(controller.db_logic).delete_custom_playlist.return_value = True

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.delete_custom_playlist(
                interaction,
                "Miku Mix",
            )

        self.assertEqual(reply_author(reply_mock), "Deleted Miku Mix!")

    async def test_delete_custom_playlist_replies_when_missing(self) -> None:
        controller = make_controller()
        interaction = as_any(object())
        as_any(controller.db_logic).delete_custom_playlist.return_value = False

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            await controller.delete_custom_playlist(
                interaction,
                "Miku Mix",
            )

        self.assertEqual(
            reply_author(reply_mock),
            "Miku Mix was not found!",
        )

    async def test_play_custom_playlist_queues_ordered_songs(self) -> None:
        controller = make_controller()
        interaction = as_any(object())
        vc = as_any(object())
        songs = [
            make_song("First", "https://song.test/1"),
            make_song("Second", "https://song.test/2"),
        ]
        as_any(controller.db_logic).get_playlist_songs.return_value = songs
        controller.queue_songs = AsyncMock()
        controller.add_event = AsyncMock()

        result = await controller.play_custom_playlist(
            interaction,
            "Miku Mix",
            vc,
        )

        self.assertEqual(result, songs)
        queue_call = as_any(controller.queue_songs).await_args
        assert queue_call is not None
        playlist = queue_call.args[1]
        self.assertIsInstance(playlist, Playlist)
        self.assertEqual(playlist.songs, songs)
        self.assertEqual(playlist.playlist_title, "Custom Playlist: Miku Mix")
        embed_data = playlist.return_embed().to_dict()
        self.assertNotIn("url", embed_data)
        self.assertEqual(
            embed_data["thumbnail"]["url"],
            songs[0].thumbnail_url,
        )
        as_any(controller.add_event).assert_awaited_once_with(
            controller.begin_playback
        )

    async def test_play_custom_playlist_replies_when_empty(self) -> None:
        controller = make_controller()
        interaction = as_any(object())

        with patch.object(
            controller_module,
            "reply",
            new=AsyncMock(),
        ) as reply_mock:
            result = await controller.play_custom_playlist(
                interaction,
                "Miku Mix",
                as_any(object()),
            )

        self.assertEqual(result, [])
        self.assertEqual(
            reply_author(reply_mock),
            "Miku Mix is empty or missing!",
        )

    async def test_playlist_operations_reply_on_db_errors(self) -> None:
        controller = make_controller()
        interaction = as_any(object())
        song = make_song("Melt", "https://song.test/melt")
        db_error = aiosqlite.OperationalError("database unavailable")

        operations = [
            (
                controller.remove_song_from_custom_playlist(
                    interaction,
                    "Miku Mix",
                    song.webpage_url,
                ),
                as_any(controller.db_logic).remove_song_from_playlist,
                "Error occurred removing song from playlist, try again!",
            ),
            (
                controller.delete_custom_playlist(
                    interaction,
                    "Miku Mix",
                ),
                as_any(controller.db_logic).delete_custom_playlist,
                "Error occurred deleting playlist, try again!",
            ),
            (
                controller.play_custom_playlist(
                    interaction,
                    "Miku Mix",
                    as_any(object()),
                ),
                as_any(controller.db_logic).get_playlist_songs,
                "Error occurred loading playlist, try again!",
            ),
        ]

        for operation, db_method, expected_message in operations:
            with self.subTest(expected_message):
                db_method.side_effect = db_error
                with patch.object(
                    controller_module,
                    "reply",
                    new=AsyncMock(),
                ) as reply_mock:
                    result = await operation

                self.assertEqual(reply_author(reply_mock), expected_message)
                if expected_message.startswith("Error occurred loading"):
                    self.assertEqual(result, [])
                db_method.side_effect = None


class EventLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_is_idempotent_and_executes_queued_events(self) -> None:
        controller = make_controller()
        handled = asyncio.Event()

        async def handler(value: int) -> None:
            self.assertEqual(value, 39)
            handled.set()

        await controller.run()
        first_task = controller.task
        await controller.run()
        self.assertIs(controller.task, first_task)

        await controller.add_event(handler, 39)
        await asyncio.wait_for(handled.wait(), timeout=1)
        await asyncio.wait_for(controller.queue.join(), timeout=1)
        await controller.stop()
        await asyncio.wait_for(controller.queue.join(), timeout=1)

        self.assertIsNotNone(first_task)
        assert first_task is not None
        await asyncio.wait_for(first_task, timeout=1)

    async def test_main_loop_survives_a_failing_event(self) -> None:
        controller = make_controller()
        completed = asyncio.Event()

        async def failing() -> None:
            raise RuntimeError("event failed")

        async def succeeding() -> None:
            completed.set()

        await controller.run()
        await controller.add_event(failing)
        await controller.add_event(succeeding)
        await asyncio.wait_for(completed.wait(), timeout=1)
        task = controller.task
        await controller.stop()
        await asyncio.wait_for(controller.queue.join(), timeout=1)
        self.assertIsNone(controller.task)
        assert task is not None
        await task


class CacheAndQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_song_cache_lazily_deletes_expired_entries(self) -> None:
        controller = make_controller()

        with patch.object(
            song_cache_module,
            "time",
            module_proxy(song_cache_module.time, time=Mock(return_value=1000)),
        ):
            cached_song = CachedSong(
                "https://googlevideo.test/audio?expire=1400"
            )
            await controller.song_cache.add_key("song", cached_song)
            self.assertEqual(
                await controller.song_cache.get("song"), cached_song
            )

        with patch.object(
            song_cache_module,
            "time",
            module_proxy(song_cache_module.time, time=Mock(return_value=1101)),
        ):
            self.assertIsNone(await controller.song_cache.get("song"))

        self.assertEqual(await controller.song_cache.get_size(), 0)

    async def test_cached_song_default_expiry_is_set_at_creation(self) -> None:
        controller = make_controller()

        with patch.object(
            song_cache_module,
            "time",
            module_proxy(song_cache_module.time, time=Mock(return_value=1000)),
        ):
            cached_song = CachedSong("https://audio.test/source")
            await controller.song_cache.add_key("song", cached_song)

        self.assertEqual(cached_song.expiry, 2800)
        with patch.object(
            song_cache_module,
            "time",
            module_proxy(song_cache_module.time, time=Mock(return_value=2799)),
        ):
            self.assertEqual(
                await controller.song_cache.get("song"), cached_song
            )
        with patch.object(
            song_cache_module,
            "time",
            module_proxy(song_cache_module.time, time=Mock(return_value=2801)),
        ):
            self.assertIsNone(await controller.song_cache.get("song"))

    async def test_cache_song_records_only_resolved_sources(self) -> None:
        controller = make_controller()
        good = make_song("Good", "https://song.test/good")
        bad = make_song("Bad", "https://song.test/bad")

        with patch.object(
            controller_module,
            "get_audio_source",
            new=AsyncMock(
                side_effect=[CachedSong("https://audio.test/good"), None]
            ),
        ):
            await controller.cache_song(good)
            await controller.cache_song(bad)

        self.assertEqual(
            as_any(await controller.song_cache.get(good.webpage_url)).source,
            "https://audio.test/good",
        )
        self.assertIsNone(await controller.song_cache.get(bad.webpage_url))
        self.assertEqual(await controller.song_cache.get_size(), 1)

    async def test_delete_key_handles_present_and_missing_keys(
        self,
    ) -> None:
        controller = make_controller()
        await controller.song_cache.add_key("song", CachedSong("source"))

        await controller.song_cache.delete_key("song")
        await controller.song_cache.delete_key("song")

        self.assertIsNone(await controller.song_cache.get("song"))
        self.assertEqual(await controller.song_cache.get_size(), 0)

    async def test_queue_songs_adds_song_and_playlist_and_schedules_cache(
        self,
    ) -> None:
        controller = make_controller()
        channel = FakeTextChannel()
        interaction = as_any(SimpleNamespace(channel=channel))
        vc = as_any(SimpleNamespace())
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")

        with (
            patch.object(controller_module, "TextChannel", FakeTextChannel),
            patch.object(
                controller_module, "reply", new=AsyncMock()
            ) as reply_mock,
        ):
            await controller.queue_songs(interaction, first, vc)
            await controller.queue_songs(
                interaction,
                Playlist([second], playlist_title="List"),
                vc,
            )

        self.assertEqual(controller.state.songs, [first, second])
        self.assertIs(controller.state.vc, vc)
        self.assertIs(controller.state.text_channel, channel)
        self.assertEqual(reply_mock.await_count, 2)
        self.assertEqual(controller.queue.qsize(), 2)

    async def test_queue_songs_can_insert_song_and_playlist_next(self) -> None:
        controller = make_controller()
        channel = FakeTextChannel()
        interaction = as_any(SimpleNamespace(channel=channel))
        vc = as_any(SimpleNamespace())
        current = make_song("Current", "https://song.test/current")
        queued = make_song("Queued", "https://song.test/queued")
        next_song = make_song("Next", "https://song.test/next")
        playlist_first = make_song("First", "https://song.test/first")
        playlist_second = make_song("Second", "https://song.test/second")
        controller.state.songs = [current, queued]

        with (
            patch.object(controller_module, "TextChannel", FakeTextChannel),
            patch.object(controller_module, "reply", new=AsyncMock()),
        ):
            await controller.queue_songs(
                interaction, next_song, vc, play_next=True
            )
            await controller.queue_songs(
                interaction,
                Playlist(
                    [playlist_first, playlist_second],
                    playlist_title="List",
                ),
                vc,
                play_next=True,
            )

        self.assertEqual(
            controller.state.songs,
            [
                current,
                playlist_first,
                playlist_second,
                next_song,
                queued,
            ],
        )
        self.assertEqual(controller.queue.qsize(), 2)


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def test_begin_playback_uses_cache_and_starts_voice_client(
        self,
    ) -> None:
        controller = make_controller()
        song = make_song("Cached", "https://song.test/cached")
        built_source = SimpleNamespace(volume=1.0)
        channel = FakeTextChannel()
        vc = SimpleNamespace(
            is_connected=Mock(return_value=True),
            is_playing=Mock(return_value=False),
            play=Mock(),
        )
        controller.state.songs = [song]
        await controller.song_cache.add_key(
            song.webpage_url,
            CachedSong("https://audio.test/cached"),
        )
        controller.state.text_channel = as_any(channel)
        controller.state.vc = as_any(vc)

        with (
            patch.object(
                controller_module,
                "asyncio",
                module_proxy(
                    controller_module.asyncio,
                    to_thread=AsyncMock(return_value=built_source),
                ),
            ) as asyncio_proxy,
            patch.object(
                controller_module,
                "time",
                module_proxy(
                    controller_module.time,
                    monotonic=Mock(return_value=100.0),
                ),
            ),
        ):
            await controller.begin_playback()

        to_thread = asyncio_proxy.to_thread

        self.assertIs(controller.state.active_song, song)
        self.assertIs(controller.state.source, built_source)
        self.assertEqual(controller.state.song_mods.start_timestamp, 100.0)
        vc.play.assert_called_once()
        self.assertIs(vc.play.call_args.args[0], built_source)
        self.assertTrue(callable(vc.play.call_args.kwargs["after"]))
        channel.send.assert_awaited_once()
        self.assertEqual(controller.queue.qsize(), 0)
        to_thread.assert_awaited_once()

    async def test_begin_playback_resolves_cache_miss(self) -> None:
        controller = make_controller()
        song = make_song("Fresh", "https://song.test/fresh")
        vc = SimpleNamespace(
            is_connected=Mock(return_value=True),
            is_playing=Mock(return_value=False),
            play=Mock(),
        )
        controller.state.songs = [song]
        controller.state.vc = as_any(vc)
        source = CachedSong("https://googlevideo.test/fresh")

        with (
            patch.object(
                controller_module,
                "get_audio_source",
                new=AsyncMock(return_value=source),
            ),
            patch.object(
                controller_module,
                "asyncio",
                module_proxy(
                    controller_module.asyncio,
                    to_thread=AsyncMock(
                        return_value=SimpleNamespace(volume=1.0)
                    ),
                ),
            ),
        ):
            await controller.begin_playback()

        self.assertEqual(
            await controller.song_cache.get(song.webpage_url),
            source,
        )
        vc.play.assert_called_once()

    async def test_stale_cache_retry_does_not_announce_or_count_twice(
        self,
    ) -> None:
        controller = make_controller()
        song = make_song("Cached", "https://song.test/cached")
        channel = FakeTextChannel()
        vc = SimpleNamespace(
            is_connected=Mock(return_value=True),
            is_playing=Mock(return_value=False),
            play=Mock(),
        )
        controller.state.songs = [song]
        controller.state.text_channel = as_any(channel)
        controller.state.vc = as_any(vc)
        await controller.song_cache.add_key(
            song.webpage_url,
            CachedSong("https://audio.test/stale"),
        )

        with (
            patch.object(
                controller_module,
                "get_audio_source",
                new=AsyncMock(
                    return_value=CachedSong("https://audio.test/fresh")
                ),
            ),
            patch.object(
                controller_module,
                "asyncio",
                module_proxy(
                    controller_module.asyncio,
                    to_thread=AsyncMock(
                        return_value=SimpleNamespace(volume=1.0)
                    ),
                ),
            ),
        ):
            await controller.begin_playback()
            await controller.finished_playback("HTTP error 403 Forbidden")

            event = await controller.queue.get()
            assert isinstance(event, Event)
            await event.func_to_execute()
            controller.queue.task_done()

        self.assertEqual(vc.play.call_count, 2)
        channel.send.assert_awaited_once()
        as_any(
            controller.db_logic
        ).insert_song_playback.assert_awaited_once_with(song, controller.id)
        self.assertEqual(
            as_any(await controller.song_cache.get(song.webpage_url)).source,
            "https://audio.test/fresh",
        )
        self.assertEqual(controller.queue.qsize(), 0)

    async def test_soundcloud_403_retry_resolves_stable_webpage_url(
        self,
    ) -> None:
        webpage_url = "https://soundcloud.com/miku/track"
        stale_media_url = "https://cf-media.sndcdn.test/stale"
        fresh_media_url = "https://cf-media.sndcdn.test/fresh"
        metadata_ydl = MagicMock()
        metadata_ydl.__enter__.return_value = metadata_ydl
        metadata_ydl.extract_info.return_value = {
            "title": "SoundCloud Track",
            "url": stale_media_url,
            "webpage_url": webpage_url,
            "duration": 90,
            "view_count": 8,
            "formats": [{"format_id": "http_mp3_128"}],
        }
        playback_ydl = MagicMock()
        playback_ydl.__enter__.return_value = playback_ydl
        playback_ydl.extract_info.return_value = {"url": fresh_media_url}
        audio_resolver = resolver_module.AudioInfoResolver(as_any(object()))

        with patch.object(
            resolver_module,
            "YoutubeDL",
            side_effect=[metadata_ydl, playback_ydl],
        ) as ydl_class:
            song = audio_resolver.get_soundcloud_info(webpage_url)
            self.assertIsInstance(song, Song)
            assert song is not None

            controller = make_controller()
            built_source = SimpleNamespace(volume=1.0)
            channel = FakeTextChannel()
            vc = SimpleNamespace(
                is_connected=Mock(return_value=True),
                is_playing=Mock(return_value=False),
                play=Mock(),
            )
            controller.state.songs = [song]
            controller.state.text_channel = as_any(channel)
            controller.state.vc = as_any(vc)
            await controller.song_cache.add_key(
                song.webpage_url,
                CachedSong(stale_media_url),
            )
            self.assertEqual(
                as_any(await controller.song_cache.get(webpage_url)).source,
                stale_media_url,
            )

            with patch.object(
                controller_module,
                "build_audio",
                return_value=built_source,
            ) as build_audio:
                await controller.begin_playback()
                await controller.finished_playback("HTTP error 403 Forbidden")

                event = await controller.queue.get()
                assert isinstance(event, Event)
                await event.func_to_execute()
                controller.queue.task_done()

        self.assertEqual(song.webpage_url, webpage_url)
        self.assertEqual(
            ydl_class.call_args_list,
            [
                call(params=resolver_module.SOUNDCLOUD_INFO_PARAMS),
                call(resolver_module.SOUNDCLOUD_AUDIO_PARAMS),
            ],
        )
        metadata_ydl.extract_info.assert_called_once_with(
            webpage_url, download=False
        )
        playback_ydl.extract_info.assert_called_once_with(
            url=webpage_url, download=False
        )
        self.assertEqual(
            [args.args[1] for args in build_audio.call_args_list],
            [stale_media_url, fresh_media_url],
        )
        self.assertEqual(
            as_any(await controller.song_cache.get(webpage_url)).source,
            fresh_media_url,
        )
        self.assertEqual(vc.play.call_count, 2)
        channel.send.assert_awaited_once()

    async def test_begin_playback_skips_unresolvable_song(self) -> None:
        controller = make_controller()
        broken = make_song("Broken", "https://song.test/broken")
        next_song = make_song("Next", "https://song.test/next")
        channel = FakeTextChannel()
        controller.state.songs = [broken, next_song]
        controller.state.vc = as_any(
            SimpleNamespace(
                is_connected=Mock(return_value=True),
                is_playing=Mock(return_value=False),
            )
        )
        controller.state.text_channel = as_any(channel)

        with patch.object(
            controller_module,
            "get_audio_source",
            new=AsyncMock(return_value=None),
        ):
            await controller.begin_playback()

        self.assertEqual(controller.state.songs, [next_song])
        self.assertIs(controller.state.active_song, next_song)
        channel.send.assert_awaited_once()
        self.assertEqual(controller.queue.qsize(), 1)

    async def test_finished_playback_advances_or_loops_normal_completion(
        self,
    ) -> None:
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")

        controller = make_controller()
        controller.state.songs = [first, second]
        controller.state.active_song = first
        controller.state.song_mods.start_timestamp = 10.0
        controller.state.song_mods.position_offset_s = 20.0
        await controller.finished_playback("")

        self.assertEqual(controller.state.songs, [second])
        self.assertIs(controller.state.active_song, second)
        self.assertIsNone(controller.state.song_mods.start_timestamp)
        self.assertEqual(controller.state.song_mods.position_offset_s, 0)
        self.assertEqual(controller.queue.qsize(), 1)

        looping = make_controller()
        looping.state.songs = [first, second]
        looping.state.active_song = first
        looping.state.song_mods.song_loop = True
        await looping.finished_playback("")
        self.assertEqual(looping.state.songs, [first, second])
        self.assertIs(looping.state.active_song, first)

    async def test_finished_playback_rotates_loop_all_queue(self) -> None:
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")
        third = make_song("Third", "https://song.test/3")

        controller = make_controller()
        controller.state.songs = [first, second, third]
        controller.state.active_song = first
        controller.state.song_mods.song_loop_all = True

        await controller.finished_playback("")

        self.assertEqual(controller.state.songs, [second, third, first])
        self.assertIs(controller.state.active_song, second)
        self.assertEqual(controller.queue.qsize(), 1)

    async def test_finished_playback_recovers_stale_cached_source(
        self,
    ) -> None:
        for song_loop, song_loop_all in (
            (False, False),
            (True, False),
            (False, True),
        ):
            with self.subTest(song_loop=song_loop, song_loop_all=song_loop_all):
                first = make_song("First", "https://song.test/1")
                second = make_song("Second", "https://song.test/2")
                controller = make_controller()
                controller.state.songs = [first, second]
                controller.state.active_song = first
                await controller.song_cache.add_key(
                    first.webpage_url,
                    CachedSong("https://audio.test/stale"),
                )
                await controller.song_cache.add_key(
                    second.webpage_url,
                    CachedSong("https://audio.test/second"),
                )
                controller.state.song_mods.song_loop = song_loop
                controller.state.song_mods.song_loop_all = song_loop_all
                controller.state.song_mods.start_timestamp = 10.0
                controller.state.song_mods.position_offset_s = 20.0

                await controller.finished_playback("HTTP error 403 Forbidden")

                self.assertEqual(controller.state.songs, [first, second])
                self.assertIs(controller.state.active_song, first)
                self.assertIsNone(
                    await controller.song_cache.get(first.webpage_url)
                )
                self.assertEqual(
                    as_any(
                        await controller.song_cache.get(second.webpage_url)
                    ).source,
                    "https://audio.test/second",
                )
                self.assertEqual(await controller.song_cache.get_size(), 1)
                self.assertIsNone(controller.state.song_mods.start_timestamp)
                self.assertEqual(
                    controller.state.song_mods.position_offset_s, 0
                )
                self.assertEqual(controller.queue.qsize(), 1)


class QueueMutationTests(unittest.IsolatedAsyncioTestCase):
    async def test_skip_disables_loop_stops_voice_and_schedules_cache(
        self,
    ) -> None:
        controller = make_controller()
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")
        vc = SimpleNamespace(stop=Mock())
        controller.state.songs = [first, second]
        controller.state.active_song = first
        controller.state.song_mods.song_loop = True
        controller.state.vc = as_any(vc)

        with patch.object(
            controller_module, "reply", new=AsyncMock()
        ) as reply_mock:
            await controller.skip(as_any(object()))

        self.assertFalse(controller.state.song_mods.song_loop)
        vc.stop.assert_called_once_with()
        reply_mock.assert_awaited_once()
        self.assertIs(controller.state.active_song, second)
        self.assertEqual(controller.queue.qsize(), 2)

    async def test_stop_playback_resets_visible_state_and_keeps_cache(
        self,
    ) -> None:
        controller = make_controller()
        song = make_song("First", "https://song.test/1")
        vc = SimpleNamespace(
            is_playing=Mock(return_value=True),
            stop=Mock(),
            disconnect=AsyncMock(),
        )
        controller.state.songs = [song]
        controller.state.active_song = song
        controller.state.text_channel = as_any(FakeTextChannel())
        controller.state.vc = as_any(vc)
        await controller.song_cache.add_key(
            song.webpage_url, CachedSong("cached")
        )
        controller.state.source = as_any(SimpleNamespace(volume=1.0))
        controller.state.song_mods.volume = 0.5
        controller.state.song_mods.song_loop = True

        with patch.object(
            controller_module, "reply", new=AsyncMock()
        ) as reply_mock:
            await controller.stop_playback(as_any(object()))

        self.assertEqual(controller.state.songs, [])
        self.assertIsNone(controller.state.active_song)
        self.assertIsNone(controller.state.text_channel)
        self.assertIsNone(controller.state.vc)
        self.assertIsNone(controller.state.source)
        self.assertEqual(
            as_any(await controller.song_cache.get(song.webpage_url)).source,
            "cached",
        )
        self.assertEqual(await controller.song_cache.get_size(), 1)
        self.assertEqual(controller.state.song_mods.volume, 1.0)
        self.assertFalse(controller.state.song_mods.song_loop)
        vc.stop.assert_called_once_with()
        vc.disconnect.assert_awaited_once_with()
        reply_mock.assert_awaited_once()

    async def test_shuffle_preserves_active_song(self) -> None:
        controller = make_controller()
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")
        third = make_song("Third", "https://song.test/3")
        controller.state.songs = [first, second, third]

        def reverse(items: list[Song]) -> None:
            items.reverse()

        with (
            patch.object(controller_module, "reply", new=AsyncMock()),
            patch.object(
                controller_module,
                "random",
                module_proxy(
                    controller_module.random,
                    shuffle=Mock(side_effect=reverse),
                ),
            ),
        ):
            await controller.shuffle(as_any(object()))

        self.assertEqual(controller.state.songs, [first, third, second])
        self.assertEqual(controller.queue.qsize(), 1)

    async def test_volume_clear_loop_and_remove_mutate_queue(self) -> None:
        controller = make_controller()
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")
        third = make_song("Third", "https://song.test/3")
        source = SimpleNamespace(volume=1.0)
        controller.state.songs = [first, second, third]
        controller.state.active_song = first
        controller.state.source = as_any(source)

        with patch.object(
            controller_module, "reply", new=AsyncMock()
        ) as reply_mock:
            await controller.change_volume(0.25)
            await controller.remove_from_queue(as_any(object()), -1)
            await controller.remove_from_queue(as_any(object()), 1)
            await controller.remove_from_queue(as_any(object()), 0)
            await controller.loop_song(as_any(object()))
            await controller.loop_all(as_any(object()))
            await controller.loop_song(as_any(object()))
            await controller.clear_queue(as_any(object()))

        self.assertEqual(source.volume, 0.25)
        self.assertEqual(controller.state.songs, [first])
        self.assertTrue(controller.state.song_mods.song_loop)
        self.assertFalse(controller.state.song_mods.song_loop_all)
        self.assertEqual(reply_mock.await_count, 7)


class SongModificationTests(unittest.IsolatedAsyncioTestCase):
    def test_song_mods_build_filters_and_track_cumulative_position(
        self,
    ) -> None:
        mods = SongMods()
        mods.song_bass = 10
        mods.song_speed = 1.5
        mods.song_pitch = 1.25
        mods.start_timestamp = 100.0
        mods.position_offset_s = 30.0

        with patch.object(
            controller_module,
            "time",
            module_proxy(
                controller_module.time,
                monotonic=Mock(return_value=110.0),
            ),
        ):
            position = mods.interrupt_time()

        self.assertAlmostEqual(mods.effective_playback_rate, 1.875)
        self.assertAlmostEqual(position, 48.75)
        self.assertTrue(mods.is_nightcore())
        self.assertTrue(mods.is_song_mods_on)
        self.assertEqual(
            mods.combined_song_mods,
            ",bass=g=10,atempo=1.5,aresample=48000,"
            "asetrate=48000*1.25,aresample=48000",
        )

    async def test_nightcore_bass_and_speed_snapshot_and_restart_song(
        self,
    ) -> None:
        controller = make_controller()
        song = make_song("First", "https://song.test/1")
        vc = SimpleNamespace(stop=Mock())
        controller.state.songs = [song]
        controller.state.active_song = song
        controller.state.vc = as_any(vc)
        controller.state.song_mods.start_timestamp = 100.0

        with (
            patch.object(controller_module, "reply", new=AsyncMock()),
            patch.object(
                controller_module,
                "time",
                module_proxy(
                    controller_module.time,
                    monotonic=Mock(return_value=110.0),
                ),
            ),
        ):
            await controller.add_event(controller.nightcore, as_any(object()))
            await controller.add_event(
                controller.set_bass, as_any(object()), 8.0
            )
            await controller.add_event(
                controller.set_speed, as_any(object()), 1.5
            )
            for _ in range(3):
                event = await controller.queue.get()
                assert isinstance(event, Event)
                await event.func_to_execute()
                controller.queue.task_done()

        self.assertEqual(controller.state.song_mods.song_pitch, 1.25)
        self.assertEqual(controller.state.song_mods.song_bass, 8.0)
        self.assertEqual(controller.state.song_mods.song_speed, 1.5)
        self.assertTrue(controller.state.song_mods.modifier_restart_pending)
        self.assertEqual(controller.state.song_mods.position_offset_s, 10.0)
        self.assertEqual(controller.state.songs, [song])
        vc.stop.assert_called_once_with()

        await controller.finished_playback("")

        self.assertEqual(controller.state.songs, [song])
        self.assertEqual(controller.queue.qsize(), 1)

    async def test_effect_restart_does_not_mutate_looping_queue(
        self,
    ) -> None:
        for loop_attribute in ("song_loop", "song_loop_all"):
            with self.subTest(loop_attribute=loop_attribute):
                controller = make_controller()
                first = make_song("First", "https://song.test/1")
                second = make_song("Second", "https://song.test/2")
                vc = SimpleNamespace(stop=Mock())
                controller.state.songs = [first, second]
                controller.state.active_song = first
                controller.state.vc = as_any(vc)
                setattr(controller.state.song_mods, loop_attribute, True)
                controller.state.song_mods.start_timestamp = 100.0

                with (
                    patch.object(controller_module, "reply", new=AsyncMock()),
                    patch.object(
                        controller_module,
                        "time",
                        module_proxy(
                            controller_module.time,
                            monotonic=Mock(return_value=110.0),
                        ),
                    ),
                ):
                    await controller.nightcore(as_any(object()))

                await controller.finished_playback("")

                self.assertEqual(controller.state.songs, [first, second])
                self.assertIs(controller.state.active_song, first)
                self.assertEqual(controller.state.songs.count(first), 1)
                vc.stop.assert_called_once_with()
                self.assertEqual(controller.queue.qsize(), 1)

    async def test_song_effect_restart_is_not_logged_as_new_playback(
        self,
    ) -> None:
        controller = make_controller()
        song = make_song("First", "https://song.test/1")
        built_source = SimpleNamespace(volume=1.0)
        vc = SimpleNamespace(
            stop=Mock(),
            is_connected=Mock(return_value=True),
            is_playing=Mock(return_value=False),
            play=Mock(),
        )
        controller.state.songs = [song]
        controller.state.active_song = song
        controller.state.vc = as_any(vc)
        controller.state.song_mods.start_timestamp = 100.0
        await controller.song_cache.add_key(
            song.webpage_url, CachedSong("https://audio.test/1")
        )

        with (
            patch.object(controller_module, "reply", new=AsyncMock()),
            patch.object(
                controller_module,
                "time",
                module_proxy(
                    controller_module.time,
                    monotonic=Mock(return_value=110.0),
                ),
            ),
            patch.object(
                controller_module,
                "asyncio",
                module_proxy(
                    controller_module.asyncio,
                    to_thread=AsyncMock(return_value=built_source),
                ),
            ),
        ):
            await controller.nightcore(as_any(object()))
            await controller.finished_playback("")
            event = await controller.queue.get()
            assert isinstance(event, Event)
            await event.func_to_execute()
            controller.queue.task_done()

        self.assertFalse(controller.state.song_mods.modifier_restart_pending)
        as_any(controller.db_logic).insert_song_playback.assert_not_awaited()
        self.assertEqual(controller.state.songs, [song])
        vc.stop.assert_called_once_with()
        vc.play.assert_called_once()
        self.assertEqual(controller.queue.qsize(), 0)

    async def test_modified_restart_403_preserves_captured_position(
        self,
    ) -> None:
        controller = make_controller()
        first = make_song("First", "https://song.test/1")
        second = make_song("Second", "https://song.test/2")
        channel = FakeTextChannel()
        built_source = SimpleNamespace(volume=1.0)
        vc = SimpleNamespace(
            stop=Mock(),
            is_connected=Mock(return_value=True),
            is_playing=Mock(return_value=False),
            play=Mock(),
        )
        controller.state.songs = [first, second]
        controller.state.active_song = first
        controller.state.text_channel = as_any(channel)
        controller.state.vc = as_any(vc)
        controller.state.song_mods.start_timestamp = 100.0
        await controller.song_cache.add_key(
            first.webpage_url, CachedSong("https://audio.test/stale")
        )

        with (
            patch.object(controller_module, "reply", new=AsyncMock()),
            patch.object(
                controller_module,
                "time",
                module_proxy(
                    controller_module.time,
                    monotonic=Mock(return_value=110.0),
                ),
            ),
            patch.object(
                controller_module,
                "get_audio_source",
                new=AsyncMock(
                    return_value=CachedSong("https://audio.test/fresh")
                ),
            ) as get_audio_source,
            patch.object(
                controller_module,
                "asyncio",
                module_proxy(
                    controller_module.asyncio,
                    to_thread=AsyncMock(return_value=built_source),
                ),
            ) as asyncio_proxy,
        ):
            to_thread = asyncio_proxy.to_thread
            await controller.set_speed(as_any(object()), 1.5)
            await controller.finished_playback("")

            event = await controller.queue.get()
            assert isinstance(event, Event)
            await event.func_to_execute()
            controller.queue.task_done()

            self.assertFalse(
                controller.state.song_mods.modifier_restart_pending
            )
            self.assertEqual(controller.state.songs, [first, second])
            self.assertEqual(controller.state.song_mods.position_offset_s, 10.0)
            self.assertEqual(
                as_any(
                    await controller.song_cache.get(first.webpage_url)
                ).source,
                "https://audio.test/stale",
            )
            get_audio_source.assert_not_awaited()

            stderr_buff = to_thread.await_args_list[0].args[3]
            assert isinstance(stderr_buff, io.BytesIO)
            stderr_buff.write(b"HTTP error 403 Forbidden")
            after_callback = vc.play.call_args.kwargs["after"]
            after_callback(None)

            completion_event = await asyncio.wait_for(
                controller.queue.get(), timeout=1
            )
            assert isinstance(completion_event, Event)
            await completion_event.func_to_execute()
            controller.queue.task_done()

            event = await controller.queue.get()
            assert isinstance(event, Event)
            await event.func_to_execute()
            controller.queue.task_done()

        self.assertEqual(controller.state.songs, [first, second])
        self.assertEqual(controller.state.songs.count(first), 1)
        self.assertEqual(
            as_any(await controller.song_cache.get(first.webpage_url)).source,
            "https://audio.test/fresh",
        )
        self.assertFalse(controller.state.song_mods.modifier_restart_pending)
        as_any(controller.db_logic).insert_song_playback.assert_not_awaited()
        channel.send.assert_not_awaited()
        get_audio_source.assert_awaited_once_with(first)
        vc.stop.assert_called_once_with()
        self.assertEqual(vc.play.call_count, 2)
        self.assertEqual(controller.queue.qsize(), 0)


class AvailabilityTests(unittest.IsolatedAsyncioTestCase):
    @override
    def setUp(self) -> None:
        self.clock = Mock(return_value=1000.0)
        self.enterContext(
            patch.object(
                song_cache_module,
                "time",
                module_proxy(song_cache_module.time, time=self.clock),
            )
        )
        self.build = self.enterContext(
            patch.object(controller_module, "build_audio")
        )
        self.resolve = self.enterContext(
            patch.object(controller_module, "get_audio_source", new=AsyncMock())
        )
        self.enterContext(
            patch.object(controller_module, "reply", new=AsyncMock())
        )
        self.song = make_song("First", "https://song.test/1")
        self.next_song = make_song("Next", "https://song.test/2")
        self.source = CachedSong("https://audio.test/1", 1005.5)
        self.resolve.return_value = self.source

    def controller(self) -> GuildStateController:
        controller = make_controller()
        vc = Mock()
        vc.is_playing.return_value = False
        vc.is_connected.return_value = True
        controller.state.vc = vc
        controller.state.text_channel = as_any(FakeTextChannel())
        controller.state.songs = [self.song, self.next_song]
        controller.monitor = Mock()
        return controller

    async def run_event(self, controller: GuildStateController) -> None:
        event = await asyncio.wait_for(controller.queue.get(), timeout=1)
        assert isinstance(event, Event)
        await event.func_to_execute()
        controller.queue.task_done()

    def test_source_states_and_invalid_times(self) -> None:
        self.assertEqual(self.source.state, SourceState.WAITING)
        self.assertEqual(self.source.remaining_wait, 5.5)
        for value in (None, "invalid", "inf", float("nan"), -1, 999):
            source = CachedSong.from_format("https://audio.test/1", value)
            assert source is not None
            self.assertEqual(source.state, SourceState.AVAILABLE)
            self.assertEqual(source.remaining_wait, 0)
        self.assertIsNone(CachedSong.from_format(None, 1001))
        self.clock.return_value = 1005.5
        self.assertEqual(self.source.state, SourceState.AVAILABLE)
        self.clock.return_value = self.source.expiry
        self.assertEqual(self.source.state, SourceState.EXPIRED)

    async def test_wait_rechecks_time_without_duplicate_resolution(
        self,
    ) -> None:
        controller = self.controller()
        await controller.cache_song(self.song)
        loop = asyncio.get_running_loop()
        with patch.object(loop, "call_later") as timer:
            await controller.begin_playback()
            await controller.begin_playback()
            await controller.cache_song(self.song)
            timer.assert_called_once()
            delay, enqueue, event = timer.call_args.args
            self.assertEqual(delay, 5.5)
            enqueue(event)
        self.build.assert_not_called()
        self.assertIs(
            await controller.song_cache.get(self.song.webpage_url), self.source
        )
        self.clock.return_value = 1005.5
        await self.run_event(controller)
        await controller.begin_playback()
        self.resolve.assert_awaited_once_with(self.song)
        self.build.assert_called_once()
        self.assertEqual(self.build.call_args.args[1], self.source.source)
        as_any(controller.state.vc).play.assert_called_once()
        as_any(controller.monitor).observe_playback.assert_any_call(
            "new_song", "source_waiting"
        )

    async def test_expired_while_waiting_resolves_again(self) -> None:
        controller = self.controller()
        await controller.song_cache.add_key(self.song.webpage_url, self.source)
        with patch.object(asyncio.get_running_loop(), "call_later") as timer:
            await controller.begin_playback()
        self.clock.return_value = self.source.expiry
        self.resolve.return_value = CachedSong("fresh")
        _, enqueue, event = timer.call_args.args
        enqueue(event)
        await self.run_event(controller)
        self.resolve.assert_awaited_once()
        self.assertEqual(self.build.call_args.args[1], "fresh")

    async def test_skip_invalidates_queued_timer_and_advances_once(
        self,
    ) -> None:
        controller = self.controller()
        with patch.object(asyncio.get_running_loop(), "call_later") as timer:
            await controller.begin_playback()
        _, enqueue, event = timer.call_args.args
        enqueue(event)
        await controller.skip(as_any(object()))
        timer.return_value.cancel.assert_called_once()
        self.clock.return_value = 1006
        await self.run_event(controller)
        self.build.assert_not_called()
        self.assertIs(controller.state.active_song, self.next_song)
        await self.run_event(controller)
        self.resolve.assert_awaited_with(self.next_song)
        self.build.assert_called_once()

    async def test_stop_and_shutdown_cancel_only_their_own_wait(self) -> None:
        first, second = self.controller(), self.controller()
        as_any(first.state.vc).disconnect = AsyncMock()
        await first.begin_playback()
        await second.begin_playback()
        first_timer = first._wait_timer
        second_timer = second._wait_timer
        assert first_timer is not None and second_timer is not None
        await first.stop_playback(as_any(object()))
        self.assertTrue(first_timer.cancelled())
        self.assertFalse(second_timer.cancelled())
        await second.stop()
        self.assertTrue(second_timer.cancelled())
        self.build.assert_not_called()

    async def test_five_retries_then_advance_even_if_notification_fails(
        self,
    ) -> None:
        for mode in ("song_loop", "song_loop_all"):
            with self.subTest(mode=mode):
                controller = self.controller()
                setattr(controller.state.song_mods, mode, True)
                controller.state.songs = [self.song, self.song]
                self.resolve.return_value = CachedSong("signed-secret")
                await controller.begin_playback()
                vc = as_any(controller.state.vc)
                send = as_any(controller.state.text_channel).send
                send.side_effect = RuntimeError("channel unavailable")
                with self.assertLogs(
                    controller_module.logger, level="WARNING"
                ) as logs:
                    for attempt in range(6):
                        self.assertEqual(vc.play.call_count, attempt + 1)
                        self.build.call_args.args[2].write(
                            b"403 Forbidden signed-secret"
                        )
                        vc.play.call_args.kwargs["after"](None)
                        await self.run_event(controller)
                        if attempt < 5:
                            self.assertEqual(len(controller.state.songs), 2)
                            await self.run_event(controller)
                self.assertNotIn("signed-secret", str(logs.output))
                self.assertEqual(
                    [
                        vars(r)["retry_count"]
                        for r in logs.records
                        if r.levelname == "WARNING"
                    ],
                    [1, 2, 3, 4, 5],
                )
                self.assertEqual(controller.state.songs, [self.song])
                self.assertIsNone(
                    await controller.song_cache.get(self.song.webpage_url)
                )
                as_any(controller.monitor).observe_playback.assert_any_call(
                    "stale_restart", "stale_retry_exhausted"
                )
                self.assertEqual(send.await_count, 2)
                as_any(
                    controller.db_logic
                ).insert_song_playback.assert_awaited_once()
                send.side_effect = None
                await self.run_event(controller)
                await controller.finished_playback("403 Forbidden")
                await self.run_event(controller)
                self.assertEqual(vc.play.call_count, 8)
                self.assertEqual(controller.state.songs, [self.song])

    async def test_replacement_wait_preserves_playback_type_and_budget(
        self,
    ) -> None:
        controller = self.controller()
        await controller.song_cache.add_key(
            self.song.webpage_url, CachedSong("first")
        )
        await controller.begin_playback()
        await controller.finished_playback("403 Forbidden")
        with patch.object(asyncio.get_running_loop(), "call_later") as timer:
            event = controller.queue.get_nowait()
            assert isinstance(event, Event)
            await event.func_to_execute()
            controller.queue.task_done()
        self.build.assert_called_once()
        self.clock.return_value = 1006
        _, enqueue, event = timer.call_args.args
        enqueue(event)
        await self.run_event(controller)
        self.assertEqual(controller._stale_retries, 1)
        as_any(controller.db_logic).insert_song_playback.assert_awaited_once()
        as_any(controller.state.text_channel).send.assert_awaited_once()
        await controller.finished_playback("")
        self.assertEqual(controller._stale_retries, 0)
        self.assertIs(controller.state.active_song, self.next_song)

    async def test_late_403_callback_cannot_restart_skipped_song(self) -> None:
        controller = self.controller()
        self.resolve.return_value = CachedSong("ready")
        await controller.begin_playback()
        after = as_any(controller.state.vc).play.call_args.kwargs["after"]
        self.build.call_args.args[2].write(b"403 Forbidden")
        await controller.skip(as_any(object()))
        after(None)
        await self.run_event(controller)  # start next track
        await self.run_event(controller)  # schedule cache
        await self.run_event(controller)  # stale callback
        self.assertTrue(controller.queue.empty())
        self.assertIs(controller.state.active_song, self.next_song)
        self.assertEqual(controller._stale_retries, 0)
        self.assertEqual(self.build.call_count, 2)

    async def test_timer_rechecks_availability_and_voice_connection(
        self,
    ) -> None:
        controller = self.controller()
        with patch.object(asyncio.get_running_loop(), "call_later") as timer:
            await controller.begin_playback()
            _, enqueue, event = timer.call_args.args
            self.clock.return_value = 1004
            enqueue(event)
            queued = controller.queue.get_nowait()
            assert isinstance(queued, Event)
            await queued.func_to_execute()
            controller.queue.task_done()
            delay, enqueue, event = timer.call_args.args
            self.assertEqual(delay, 1.5)
        self.clock.return_value = 1006
        as_any(controller.state.vc).is_connected.return_value = False
        enqueue(event)
        await self.run_event(controller)
        self.resolve.assert_awaited_once()
        self.build.assert_not_called()
