from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any, override
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

import aiohttp
from multidict import CIMultiDict
from yt_dlp.utils import DownloadError

import hatsune_miku_bot.audio.audio_resolver as resolver
from hatsune_miku_bot.audio.song_playlist_classes import Playlist, Song
from tests.helpers import module_proxy


def as_any(value: object) -> Any:
    return value


class AsyncResponseContext:
    def __init__(
        self, response: object | None = None, error: Exception | None = None
    ):
        self.response = response
        self.error = error

    async def __aenter__(self):
        if self.error:
            raise self.error
        return self.response

    async def __aexit__(self, *_args: object) -> None:
        return None


def ydl_context(ydl: MagicMock) -> MagicMock:
    context = MagicMock()
    context.__enter__.return_value = ydl
    context.__exit__.return_value = None
    return context


def spotify_song() -> Song:
    return Song(
        "World is Mine - Hatsune Miku",
        "https://open.spotify.test/track/1",
        "https://image.test/cover.jpg",
        "210",
        "0",
    )


def spotify_response_error(
    status: int, headers: dict[str, str] | None = None
) -> aiohttp.ClientResponseError:
    return aiohttp.ClientResponseError(
        as_any(SimpleNamespace(real_url="https://api.spotify.test")),
        (),
        status=status,
        message="Spotify request failed",
        headers=CIMultiDict(headers) if headers is not None else None,
    )


class SpotifyRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_token_skips_missing_credentials_and_cached_token(
        self,
    ) -> None:
        client = SimpleNamespace(post=Mock())
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.client_id = None
        audio_resolver.client_secret = None

        await audio_resolver.get_token()
        client.post.assert_not_called()

        audio_resolver.client_id = "client"
        audio_resolver.client_secret = "secret"
        audio_resolver.token = "cached"
        audio_resolver.token_expiry = 10_000
        with patch.object(
            resolver,
            "time",
            module_proxy(resolver.time, time=Mock(return_value=100)),
        ):
            await audio_resolver.get_token()
        client.post.assert_not_called()

    async def test_get_token_retries_client_error_then_caches_token(
        self,
    ) -> None:
        response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(
                return_value={"access_token": "new-token", "expires_in": 3600}
            ),
        )
        client = SimpleNamespace(
            post=Mock(
                side_effect=[
                    AsyncResponseContext(error=aiohttp.ClientConnectionError()),
                    AsyncResponseContext(response),
                ]
            )
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.client_id = "client"
        audio_resolver.client_secret = "secret"

        with (
            patch.object(
                resolver,
                "asyncio",
                module_proxy(resolver.asyncio, sleep=AsyncMock()),
            ) as asyncio_proxy,
            patch.object(
                resolver,
                "random",
                module_proxy(resolver.random, randint=Mock(return_value=60)),
            ),
            patch.object(
                resolver,
                "time",
                module_proxy(resolver.time, time=Mock(return_value=100)),
            ),
        ):
            await audio_resolver.get_token()

        sleep = asyncio_proxy.sleep

        self.assertEqual(audio_resolver.token, "new-token")
        self.assertEqual(audio_resolver.token_expiry, 3640)
        self.assertEqual(client.post.call_count, 2)
        sleep.assert_awaited_once_with(1)

    async def test_spotify_get_request_fetches_json_with_bearer_token(
        self,
    ) -> None:
        response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(return_value={"name": "Miku"}),
        )
        client = SimpleNamespace(
            get=Mock(return_value=AsyncResponseContext(response))
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.token = "token"
        audio_resolver.token_expiry = float("inf")

        result = await audio_resolver.spotify_get_request(
            "https://api.spotify.test/track/1", {"market": "US"}
        )

        self.assertEqual(result, {"name": "Miku"})
        client.get.assert_called_once_with(
            "https://api.spotify.test/track/1",
            headers={"Authorization": "Bearer token"},
            params={"market": "US"},
        )

    async def test_spotify_get_request_refreshes_token_after_401(self) -> None:
        response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(return_value={"name": "Miku"}),
        )
        token_response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(
                return_value={"access_token": "new-token", "expires_in": 3600}
            ),
        )
        client = SimpleNamespace(
            get=Mock(
                side_effect=[
                    AsyncResponseContext(error=spotify_response_error(401)),
                    AsyncResponseContext(response),
                ]
            ),
            post=Mock(return_value=AsyncResponseContext(token_response)),
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.client_id = "client"
        audio_resolver.client_secret = "secret"
        audio_resolver.token = "rejected-token"
        audio_resolver.token_expiry = float("inf")

        with (
            patch.object(
                resolver,
                "time",
                module_proxy(resolver.time, time=Mock(return_value=100)),
            ),
            patch.object(
                resolver,
                "random",
                module_proxy(resolver.random, randint=Mock(return_value=60)),
            ),
        ):
            result = await audio_resolver.spotify_get_request(
                "https://api.spotify.test/track/1", {"market": "US"}
            )

        self.assertEqual(result, {"name": "Miku"})
        self.assertEqual(audio_resolver.token, "new-token")
        client.post.assert_called_once()
        self.assertEqual(
            client.get.call_args_list,
            [
                call(
                    "https://api.spotify.test/track/1",
                    headers={"Authorization": "Bearer rejected-token"},
                    params={"market": "US"},
                ),
                call(
                    "https://api.spotify.test/track/1",
                    headers={"Authorization": "Bearer new-token"},
                    params={"market": "US"},
                ),
            ],
        )

    async def test_spotify_get_request_honors_retry_after_429(self) -> None:
        response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(return_value={"name": "Miku"}),
        )
        client = SimpleNamespace(
            get=Mock(
                side_effect=[
                    AsyncResponseContext(
                        error=spotify_response_error(429, {"Retry-After": "7"})
                    ),
                    AsyncResponseContext(response),
                ]
            )
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.token = "token"
        audio_resolver.token_expiry = float("inf")

        with (
            patch.object(
                resolver,
                "asyncio",
                module_proxy(resolver.asyncio, sleep=AsyncMock()),
            ) as asyncio_proxy,
            patch.object(
                resolver,
                "random",
                module_proxy(resolver.random, randint=Mock(return_value=5)),
            ),
        ):
            result = await audio_resolver.spotify_get_request(
                "https://api.spotify.test/track/1", {"market": "US"}
            )

        sleep = asyncio_proxy.sleep
        self.assertEqual(result, {"name": "Miku"})
        self.assertEqual(client.get.call_count, 2)
        sleep.assert_awaited_once_with(12)

    async def test_spotify_get_request_bounds_repeated_429_retries(
        self,
    ) -> None:
        client = SimpleNamespace(
            get=Mock(
                return_value=AsyncResponseContext(
                    error=spotify_response_error(429, {"Retry-After": "2"})
                )
            )
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.token = "token"
        audio_resolver.token_expiry = float("inf")

        with (
            patch.object(
                resolver,
                "asyncio",
                module_proxy(resolver.asyncio, sleep=AsyncMock()),
            ) as asyncio_proxy,
            patch.object(
                resolver,
                "random",
                module_proxy(resolver.random, randint=Mock(return_value=5)),
            ),
        ):
            result = await audio_resolver.spotify_get_request(
                "https://api.spotify.test/track/1", {"market": "US"}
            )

        sleep = asyncio_proxy.sleep
        self.assertIsNone(result)
        self.assertEqual(client.get.call_count, 3)
        self.assertEqual(sleep.await_args_list, [call(7), call(7)])

    async def test_get_spotify_info_routes_track_album_and_playlist(
        self,
    ) -> None:
        audio_resolver = resolver.AudioInfoResolver(as_any(SimpleNamespace()))
        track_payload = {
            "name": "Melt",
            "duration_ms": 200_000,
            "artists": [{"name": "ryo"}],
            "external_urls": {"spotify": "https://open.spotify.test/track/1"},
            "album": {"images": [{"url": "https://image.test/song.jpg"}]},
        }
        metadata = {
            "name": "Collection",
            "images": [{"url": "https://image.test/list.jpg"}],
        }

        with patch.object(
            audio_resolver,
            "spotify_get_request",
            new=AsyncMock(return_value=track_payload),
        ):
            track = await audio_resolver.get_spotify_info("track/1", "1")

        for path_type, is_album, item in (
            ("album/1", True, track_payload),
            ("playlist/1", False, {"track": track_payload}),
        ):
            with self.subTest(path_type=path_type):
                with patch.object(
                    audio_resolver,
                    "spotify_get_request",
                    new=AsyncMock(
                        side_effect=[
                            metadata,
                            {"items": [item], "next": None},
                        ]
                    ),
                ):
                    result = await audio_resolver.get_spotify_info(
                        path_type, "1"
                    )
                self.assertIsInstance(result, Playlist)
                self.assertEqual(as_any(result).length, 1)
                self.assertEqual(is_album, path_type.startswith("album"))

        self.assertIsInstance(track, Song)

    async def test_get_spotify_info_returns_none_for_unusable_collections(
        self,
    ) -> None:
        audio_resolver = resolver.AudioInfoResolver(as_any(SimpleNamespace()))
        metadata = {
            "name": "Empty Collection",
            "images": [{"url": "https://image.test/list.jpg"}],
        }

        for (
            path_type,
            metadata_url,
            tracks_url,
            metadata_params,
            tracks_params,
            unusable_item,
        ) in (
            (
                "album/1",
                resolver.SP_ALBUM_LINK + "1",
                resolver.SP_ALBUM_LINK + "1/tracks",
                resolver.SP_ALBUM_METADATA,
                resolver.SP_ALBUM_SONG_METADATA,
                None,
            ),
            (
                "playlist/1",
                resolver.SP_PLAYLIST_LINK + "1",
                resolver.SP_PLAYLIST_LINK + "1/tracks",
                resolver.SP_PLAYLIST_METADATA,
                resolver.SP_PLAYLIST_SONG_METADATA,
                {"track": None},
            ),
        ):
            with (
                self.subTest(path_type=path_type),
                patch.object(
                    audio_resolver,
                    "spotify_get_request",
                    new=AsyncMock(return_value=metadata),
                ) as get_request,
                patch.object(
                    audio_resolver,
                    "spotify_get_paginated_request",
                    new=AsyncMock(return_value={"items": [unusable_item]}),
                ) as get_paginated_request,
            ):
                result = await audio_resolver.get_spotify_info(path_type, "1")

            self.assertIsNone(result)
            get_request.assert_awaited_once_with(
                metadata_url, params=metadata_params
            )
            get_paginated_request.assert_awaited_once_with(
                tracks_url, params=tracks_params
            )

    async def test_spotify_paginated_request_combines_all_pages(self) -> None:
        audio_resolver = resolver.AudioInfoResolver(as_any(SimpleNamespace()))
        first_item = {"name": "First"}
        second_item = {"name": "Second"}
        third_item = {"name": "Third"}
        second_page_url = "https://api.spotify.test/tracks?offset=1"
        third_page_url = "https://api.spotify.test/tracks?offset=2"
        params = {"market": "US"}

        with patch.object(
            audio_resolver,
            "spotify_get_request",
            new=AsyncMock(
                side_effect=[
                    {"items": [first_item], "next": second_page_url},
                    {"items": [second_item], "next": third_page_url},
                    {"items": [third_item], "next": None},
                ]
            ),
        ) as get_request:
            result = await audio_resolver.spotify_get_paginated_request(
                "https://api.spotify.test/tracks", params
            )

        self.assertEqual(
            result, {"items": [first_item, second_item, third_item]}
        )
        self.assertEqual(
            get_request.await_args_list,
            [
                call("https://api.spotify.test/tracks", params),
                call(second_page_url, {}),
                call(third_page_url, {}),
            ],
        )

    async def test_spotify_pagination_refreshes_expired_token_between_pages(
        self,
    ) -> None:
        second_page_url = "https://api.spotify.test/tracks?offset=1"
        first_item = {"name": "First"}
        second_item = {"name": "Second"}
        first_page = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(
                return_value={
                    "items": [first_item],
                    "next": second_page_url,
                }
            ),
        )
        second_page = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(return_value={"items": [second_item], "next": None}),
        )
        token_response = SimpleNamespace(
            raise_for_status=Mock(),
            json=AsyncMock(
                return_value={"access_token": "new-token", "expires_in": 3600}
            ),
        )
        client = SimpleNamespace(
            get=Mock(
                side_effect=[
                    AsyncResponseContext(first_page),
                    AsyncResponseContext(second_page),
                ]
            ),
            post=Mock(return_value=AsyncResponseContext(token_response)),
        )
        audio_resolver = resolver.AudioInfoResolver(as_any(client))
        audio_resolver.client_id = "client"
        audio_resolver.client_secret = "secret"
        audio_resolver.token = "old-token"
        audio_resolver.token_expiry = 200

        with (
            patch.object(
                resolver,
                "time",
                module_proxy(
                    resolver.time,
                    time=Mock(side_effect=[100, 201, 201, 201]),
                ),
            ),
            patch.object(
                resolver,
                "random",
                module_proxy(resolver.random, randint=Mock(return_value=60)),
            ),
        ):
            result = await audio_resolver.spotify_get_paginated_request(
                "https://api.spotify.test/tracks", {"market": "US"}
            )

        self.assertEqual(result, {"items": [first_item, second_item]})
        self.assertEqual(audio_resolver.token, "new-token")
        client.post.assert_called_once()
        self.assertEqual(
            client.get.call_args_list,
            [
                call(
                    "https://api.spotify.test/tracks",
                    headers={"Authorization": "Bearer old-token"},
                    params={"market": "US"},
                ),
                call(
                    second_page_url,
                    headers={"Authorization": "Bearer new-token"},
                    params={},
                ),
            ],
        )


class ResolverRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_song_info_routes_search_and_supported_domains(
        self,
    ) -> None:
        audio_resolver = resolver.AudioInfoResolver(as_any(SimpleNamespace()))
        expected = spotify_song()

        with patch.object(
            resolver,
            "asyncio",
            module_proxy(
                resolver.asyncio,
                to_thread=AsyncMock(return_value=expected),
            ),
        ) as asyncio_proxy:
            to_thread = asyncio_proxy.to_thread
            self.assertIs(
                await audio_resolver.get_song_info("miku song"), expected
            )
            to_thread.assert_awaited_once_with(
                audio_resolver.search_query, "miku song"
            )

        with patch.object(
            audio_resolver,
            "get_spotify_info",
            new=AsyncMock(return_value=expected),
        ) as spotify_info:
            result = await audio_resolver.get_song_info(
                "https://open.spotify.com/track/abc123?si=1"
            )
            self.assertIs(result, expected)
            spotify_info.assert_awaited_once_with(
                "https://open.spotify.com/track/abc123?si=1", "abc123"
            )

        for url, method_name in (
            ("https://youtube.com/watch?v=1", "get_youtube_info"),
            ("https://youtu.be/1", "get_youtube_info"),
            ("https://soundcloud.com/miku/song", "get_soundcloud_info"),
        ):
            with self.subTest(url=url):
                method = getattr(audio_resolver, method_name)
                with patch.object(
                    resolver,
                    "asyncio",
                    module_proxy(
                        resolver.asyncio,
                        to_thread=AsyncMock(return_value=expected),
                    ),
                ) as asyncio_proxy:
                    to_thread = asyncio_proxy.to_thread
                    self.assertIs(
                        await audio_resolver.get_song_info(url), expected
                    )
                    to_thread.assert_awaited_once_with(method, url)

        self.assertIsNone(
            await audio_resolver.get_song_info("https://example.test/song")
        )

        with patch.object(
            resolver,
            "asyncio",
            module_proxy(resolver.asyncio, to_thread=AsyncMock()),
        ) as asyncio_proxy:
            to_thread = asyncio_proxy.to_thread
            self.assertIsNone(
                await audio_resolver.get_song_info(
                    "https://on.soundcloud.com/short-link"
                )
            )
            to_thread.assert_not_awaited()


class YtDlpResolverTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.audio_resolver = resolver.AudioInfoResolver(
            as_any(SimpleNamespace())
        )

    def test_restricted_extractors_reject_untrusted_provider_hosts(
        self,
    ) -> None:
        cases = (
            (
                resolver.YOUTUBE_INFO_PARAMS,
                "https://youtube.attacker.example/watch?v=dQw4w9WgXcQ",
            ),
            (
                resolver.SOUNDCLOUD_INFO_PARAMS,
                "https://soundcloud.attacker.example/miku/track",
            ),
            (
                resolver.SOUNDCLOUD_INFO_PARAMS,
                "https://on.soundcloud.com/short-link",
            ),
        )

        for params, url in cases:
            with (
                self.subTest(url=url),
                resolver.YoutubeDL(params=params) as ydl,
            ):
                matching_extractors = [
                    extractor.IE_NAME
                    for extractor in as_any(ydl)._ies.values()
                    if extractor.suitable(url)
                ]

                self.assertEqual(matching_extractors, ["UnsupportedURL"])

    def test_search_query_selects_playable_song_with_most_views(self) -> None:
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "entries": [
                {
                    "title": "Channel",
                    "url": "https://youtube.test/channel/miku",
                    "view_count": 10_000,
                },
                {
                    "title": "Lower",
                    "url": "https://youtube.test/watch?v=1",
                    "view_count": 10,
                },
                {
                    "title": "Higher",
                    "url": "https://youtube.test/watch?v=2",
                    "view_count": 20,
                },
            ]
        }

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            result = self.audio_resolver.search_query("world is mine")

        self.assertIsNotNone(result)
        self.assertEqual(as_any(result).title, "Higher")
        ydl_class.assert_called_once_with(params=resolver.SEARCH_PARAMS)
        ydl.extract_info.assert_called_once_with(
            "ytsearch3:world is mine", download=False, process=False
        )

    def test_search_query_returns_none_when_all_candidates_filtered(
        self,
    ) -> None:
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "entries": [
                {
                    "title": "Channel",
                    "url": "https://youtube.test/channel/miku",
                    "view_count": 10_000,
                },
                {
                    "title": "Topic Channel",
                    "url": "https://youtube.test/channel/topic",
                    "view_count": 20_000,
                },
            ]
        }

        with patch.object(resolver, "YoutubeDL", return_value=ydl_context(ydl)):
            result = self.audio_resolver.search_query("world is mine")

        self.assertIsNone(result)

    def test_get_youtube_info_returns_song_or_playlist(self) -> None:
        track_result = {
            "title": "Track",
            "url": None,
            "original_url": "https://youtube.test/watch?v=1",
            "duration": 60,
            "view_count": 5,
        }
        playlist_result = {
            "title": "Playlist",
            "original_url": "https://youtube.test/playlist?list=1",
            "entries": [track_result],
        }
        ydl = MagicMock()
        ydl.extract_info.side_effect = [track_result, playlist_result]

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            track = self.audio_resolver.get_youtube_info(
                "https://youtube.test/1"
            )
            playlist = self.audio_resolver.get_youtube_info(
                "https://youtube.test/playlist?list=1"
            )

        self.assertIsInstance(track, Song)
        self.assertEqual(
            as_any(track).webpage_url, "https://youtube.test/watch?v=1"
        )
        self.assertIsInstance(playlist, Playlist)
        self.assertEqual(
            ydl_class.call_args_list,
            [
                call(params=resolver.YOUTUBE_INFO_PARAMS),
                call(params=resolver.YOUTUBE_INFO_PARAMS),
            ],
        )

    def test_get_youtube_info_treats_url_with_list_as_playlist(
        self,
    ) -> None:
        playlist_id = "PLYVt6sUD_amTtozqHuhl0uPs2oy34HQLm"
        playlist_url = f"https://www.youtube.com/playlist?list={playlist_id}"
        urls = [
            (f"https://www.youtube.com/watch?v=NocXEwsJGOQ&list={playlist_id}"),
            (f"https://www.youtube.com/watch?list={playlist_id}&v=NocXEwsJGOQ"),
            f"https://youtu.be/NocXEwsJGOQ?list={playlist_id}",
            f"https://www.youtube.com/shorts/NocXEwsJGOQ?list={playlist_id}",
            f"https://www.youtube.com/live/NocXEwsJGOQ?list={playlist_id}",
            f"https://www.youtube.com/watch?v=AAwatchBBBB&list={playlist_id}",
        ]

        for url in urls:
            with self.subTest(url=url):
                ydl = MagicMock()
                ydl.extract_info.return_value = {
                    "title": "Playlist",
                    "original_url": playlist_url,
                    "entries": [
                        {
                            "title": "Track",
                            "url": None,
                            "original_url": (
                                "https://www.youtube.com/watch?v=NocXEwsJGOQ"
                            ),
                            "duration": 60,
                            "view_count": 5,
                        }
                    ],
                }

                with patch.object(
                    resolver, "YoutubeDL", return_value=ydl_context(ydl)
                ):
                    result = self.audio_resolver.get_youtube_info(url)

                self.assertIsInstance(result, Playlist)
                self.assertEqual(len(as_any(result).songs), 1)
                ydl.extract_info.assert_called_once_with(
                    playlist_url, download=False, process=False
                )

    def test_get_youtube_info_returns_none_for_empty_playlist(self) -> None:
        url = "https://youtube.test/playlist?list=empty"
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "title": "Empty Playlist",
            "original_url": url,
            "entries": [],
        }

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            result = self.audio_resolver.get_youtube_info(url)

        self.assertIsNone(result)
        ydl_class.assert_called_once_with(params=resolver.YOUTUBE_INFO_PARAMS)
        ydl.extract_info.assert_called_once_with(
            url, download=False, process=False
        )

    def test_get_soundcloud_info_accepts_http_mp3_track(self) -> None:
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "title": "SoundCloud Track",
            "url": "https://cf-media.sndcdn.test/stream",
            "webpage_url": "https://soundcloud.com/miku/track",
            "duration": 90,
            "view_count": 8,
            "formats": [{"format_id": "http_mp3_128"}],
        }

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            result = self.audio_resolver.get_soundcloud_info(
                "https://soundcloud.com/miku/track"
            )

        self.assertIsInstance(result, Song)
        self.assertEqual(as_any(result).title, "SoundCloud Track")
        self.assertEqual(
            as_any(result).webpage_url, "https://soundcloud.com/miku/track"
        )
        ydl_class.assert_called_once_with(
            params=resolver.SOUNDCLOUD_INFO_PARAMS
        )

    def test_download_errors_return_none(self) -> None:
        ydl = MagicMock()
        ydl.extract_info.side_effect = DownloadError("unavailable")

        with patch.object(resolver, "YoutubeDL", return_value=ydl_context(ydl)):
            self.assertIsNone(self.audio_resolver.search_query("missing"))

    def test_non_spotify_audio_source_is_resolved_without_network(self) -> None:
        song = Song(
            "Miku",
            "https://youtube.com/watch?v=1",
            "https://image.test/1.jpg",
            "60",
            "1",
        )
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "url": "https://audio.test/stream",
            "available_at": 2000000000,
        }

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            result = resolver._get_audio_source_impl(song)

        assert result is not None
        self.assertEqual(result.source, "https://audio.test/stream")
        self.assertEqual(result.available_at, 2000000000)
        ydl_class.assert_called_once_with(resolver.YOUTUBE_AUDIO_PARAMS)
        ydl.extract_info.assert_called_once_with(
            url="https://youtube.com/watch?v=1", download=False
        )

    def test_soundcloud_audio_uses_track_only_params(self) -> None:
        song = Song(
            "Miku",
            "https://soundcloud.com/miku/track",
            "https://image.test/1.jpg",
            "60",
            "1",
        )
        ydl = MagicMock()
        ydl.extract_info.return_value = {
            "url": "https://audio.test/stream",
            "available_at": 2000000000,
        }

        with patch.object(
            resolver, "YoutubeDL", return_value=ydl_context(ydl)
        ) as ydl_class:
            result = resolver._get_audio_source_impl(song)

        assert result is not None
        self.assertEqual(result.source, "https://audio.test/stream")
        self.assertEqual(result.available_at, 2000000000)
        ydl_class.assert_called_once_with(resolver.SOUNDCLOUD_AUDIO_PARAMS)

    def test_spotify_source_sanitizes_title_before_search(self) -> None:
        query = spotify_song()
        query.title = (
            "Chaos Stew -Darkness Inferno- Summoned ~Simmer My Soul~ - Camellia"
        )
        search_ydl = MagicMock()
        search_ydl.extract_info.return_value = {
            "entries": [
                {
                    "title": query.title,
                    "url": "https://youtube.com/watch?v=1",
                    "view_count": 10,
                }
            ]
        }
        audio_ydl = MagicMock()
        audio_ydl.extract_info.return_value = {
            "url": "https://audio.test/stream",
            "available_at": 2000000000,
        }

        with patch.object(
            resolver,
            "YoutubeDL",
            side_effect=[ydl_context(search_ydl), ydl_context(audio_ydl)],
        ) as ydl_class:
            result = resolver._get_spotify_source_impl(query)

        assert result is not None
        self.assertEqual(result.source, "https://audio.test/stream")
        self.assertEqual(result.available_at, 2000000000)
        self.assertEqual(
            ydl_class.call_args_list,
            [
                call(resolver.SPOTIFY_SEARCH_PARAMS),
                call(resolver.YOUTUBE_AUDIO_PARAMS),
            ],
        )
        search_ydl.extract_info.assert_called_once_with(
            "https://music.youtube.com/search?"
            "q=Chaos+Stew+-+Darkness+Inferno-+Summoned+"
            "~Simmer+My+Soul~+-+Camellia#songs",
            download=False,
            process=False,
        )
