import asyncio
import importlib
import json
import re
import sqlite3
import time
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI


# Importing the application runs the schema migrations. Keep them away from
# the user's database so the routes and real scheduler can share an isolated DB.
original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class SubscriptionApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request",
            side_effect=AssertionError("Unexpected external request during the API test"),
        ))
        for item in main.core.list_subscribe():
            main.core.delete_subscribe(item["id"])
        main.core.set_setting("ai_subscription_config", None)
        main.core.set_setting("secret", "test-signing-key")
        self.auth = {"Authorization": f"Bearer {main.issue_token('admin')}"}
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test/api/v1/",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_click_queues_full_title_and_preserves_options_when_ai_is_down(self):
        response = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "A Show With Spaces 第二季", "media_type": "tv",
            "save_dir": "/自定义/Season 02", "include_words": "原声",
            "exclude_words": "片花", "interval_min": 45,
        })
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["queued"])
        self.assertEqual(result["transfer_status"], "queued")
        sid = result["sub_id"]

        job = main.core.claim_subscribe()
        self.assertEqual(job["id"], sid)
        self.assertEqual(job["season"], 2)
        self.assertEqual(job["save_dir"], "/自定义/Season 02")
        self.assertEqual(job["interval_min"], 45)
        self.assertEqual(job["include_words"], "原声")
        self.assertEqual(job["exclude_words"], "片花")
        self.assertIsNone(main.core.claim_subscribe())

        with patch.object(main.TMDB, "search_multi", new_callable=AsyncMock, return_value=[]):
            await main.run_claimed_subscription(job)
        entries = (await self.client.get("subscribe", headers=self.auth)).json()["items"]
        self.assertEqual(entries[0]["keyword"], "A Show With Spaces 第二季")
        self.assertEqual(entries[0]["transfer_status"], "ai_unavailable")
        self.assertEqual(entries[0]["transfer_error"], "AI 服务暂不可用")
        self.assertIsNone(main.core.claim_subscribe())
        main.core.update_subscribe(sid, last_run=time.time() - 46 * 60)
        self.assertEqual(main.core.claim_subscribe()["id"], sid)

    async def test_subscription_explains_when_the_model_keeps_returning_no_answer(self):
        saved = await self.client.put("settings/ai", headers=self.auth, json={
            "profiles": [{
                "id": "custom", "name": "Custom", "provider": "custom",
                "protocol": "openai_chat", "base_url": "https://mock.example/v1",
                "model": "test-model", "api_key": "synthetic-example-key",
            }],
            "primary_id": "custom",
        })
        self.assertEqual(saved.status_code, 200)
        created = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "A Show", "media_type": "tv",
        })
        self.assertEqual(created.status_code, 200)
        sid = created.json()["sub_id"]
        job = main.core.claim_subscribe()

        def empty_answer(request):
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": None}, "finish_reason": "stop"}],
            })

        with (
            patch.object(main.TMDB, "search_multi", new_callable=AsyncMock, return_value=[]),
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=empty_answer),
        ):
            await main.run_claimed_subscription(job)

        progress = (await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)).json()
        self.assertEqual(progress["transfer_status"], "ai_unavailable")
        self.assertIn("未返回内容", progress["transfer_error"])
        self.assertNotIn("synthetic-example-key", progress["transfer_error"])

    async def test_confirmed_episodes_take_precedence_over_a_late_ai_error(self):
        sid = main.core.add_subscribe("Finished Season", season=5)
        for number in (1, 2):
            main.core.episodes.update(
                sid, 5, number, title=f"Episode {number}", state="saved",
                file_id=f"saved-{number}", watermark="watermarked" if number == 2 else "clean",
            )
        error = "AI 服务请求超时"
        main.core.update_subscribe(sid, transfer_status="ai_unavailable", transfer_error=error)
        old_record = (await self.client.get("subscribe", headers=self.auth)).json()["items"][0]
        self.assertEqual(old_record["transfer_status"], "success")
        self.assertEqual(old_record["transfer_error"], "")
        self.assertEqual(old_record["episode_counts"], {"saved": 2, "expected": 2, "watermarked": 1})

        with patch.object(main, "run_subscribe", return_value=("ai_unavailable", error, {1, 2})):
            await main.run_claimed_subscription(main.core.claim_subscribe())
        with main.core._lock:
            status, note = main.core._conn.execute(
                "SELECT transfer_status, transfer_error FROM subscribe WHERE id=?", (sid,),
            ).fetchone()
        self.assertEqual((status, note), ("success", ""))

        main.core.episodes.update(sid, 5, 3, title="Episode 3")
        with patch.object(main, "run_subscribe", return_value=("ai_unavailable", error, {1, 2, 3})):
            main.core.queue_subscribe(sid)
            await main.run_claimed_subscription(main.core.claim_subscribe())
        incomplete = (await self.client.get("subscribe", headers=self.auth)).json()["items"][0]
        self.assertEqual(incomplete["transfer_status"], "partial")
        self.assertEqual(incomplete["episode_counts"]["saved"], 2)
        self.assertIn(error, incomplete["transfer_error"])

    async def test_status_exposes_live_progress_and_clears_it_when_the_run_finishes(self):
        sid = main.core.add_subscribe("Progress Sample", season=2)
        job = main.core.claim_subscribe()
        entered = asyncio.Event()
        resume = asyncio.Event()

        async def discover(*args, progress, **kwargs):
            progress("scanning", 3, 8)
            entered.set()
            await resume.wait()
            return main.ai_subscriptions.Discovery({}, 8)

        target = main.ai_subscriptions.MediaTarget("Progress Sample", "", "tv", 2)
        with (
            patch.object(main, "_subscription_target", return_value=(target, False)),
            patch.object(main.ai_subscriptions, "discover", side_effect=discover),
        ):
            running = asyncio.create_task(main.run_claimed_subscription(job))
            try:
                await asyncio.wait_for(entered.wait(), timeout=1)
                response = await self.client.get("subscribe", headers=self.auth)
                row = response.json()["items"][0]
                self.assertEqual(row["transfer_status"], "running")
                self.assertEqual(row["transfer_progress"], {"stage": "scanning", "completed": 3, "total": 8})
            finally:
                resume.set()
                await running
        response = await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)
        self.assertEqual(response.json()["transfer_status"], "pending")
        self.assertIsNone(response.json()["transfer_progress"])

    async def test_legacy_keyword_resolves_the_season_used_for_coverage(self):
        sid = main.core.add_subscribe("Legacy 第三季", season=-1, transfer_status="ai_unavailable")
        main.core.episodes.update(sid, 2, 1, title="Wrong season", state="saved", file_id="previous")
        main.core.episodes.update(sid, 3, 1, title="Requested season")
        row = (await self.client.get("subscribe", headers=self.auth)).json()["items"][0]
        self.assertEqual(row["transfer_status"], "ai_unavailable")
        self.assertEqual(row["episode_counts"], {"saved": 0, "expected": 1, "watermarked": 0})

    async def test_reconciliation_does_not_count_wrong_season_or_deleted_files(self):
        sid = main.core.add_subscribe("Reconcile Sample", season=2)
        episodes = ({"episode_number": 1, "name": "Episode 1", "air_date": "2024-01-01"},)
        target = main.ai_subscriptions.MediaTarget("Reconcile Sample", "", "tv", 2, episodes)
        cloud = SubscriptionCloud()
        path = "/media"
        cloud.folders[path] = {"wrong": cloud.source("wrong", "S12E01 1080P.mkv")}
        main.core.episodes.update(sid, 2, 1, title="Episode 1")
        with patch.object(main, "QUARK", cloud):
            await main._reconcile_subscription_files(sid, target, path, True)
        self.assertEqual(main.core.episodes.get(sid, 2, 1)["state"], "missing")

        main.core.episodes.update(sid, 2, 1, state="saved", file_id="old", file_name="S02E01 1080P.mkv")
        with (
            patch.object(main, "QUARK", cloud),
            patch.object(cloud, "resolve_fid", side_effect=main.HTTPException(404)),
        ):
            await main._reconcile_subscription_files(sid, target, path, True)
        self.assertEqual(main.core.episodes.get(sid, 2, 1)["state"], "missing")

    async def test_reconciliation_recognizes_titleless_movie_only_in_dedicated_folder(self):
        sid = main.core.add_subscribe("给阿嬷的情书", media_type="movie", season=-1, year="2026")
        target = main.ai_subscriptions.MediaTarget("给阿嬷的情书", "2026", "movie", -1)
        cloud = SubscriptionCloud()
        movie_dir = "/影视/电影/给阿嬷的情书 (2026)"
        cloud.folders[movie_dir] = {
            "trailer": {**cloud.source("trailer", "2026.2160p.预告.mp4"), "duration": 120},
            "clip": {**cloud.source("clip", "2026.2160p.WEB-DL.short.mp4"), "duration": 300},
            "wrong-year": cloud.source("wrong-year", "2019.2160p.WEB-DL.mp4"),
            "real-4k": {**cloud.source("real-4k", "2026.2160p.WEB-DL.AAC.HDR.Vivid.60FPS.H.265.mp4"),
                        "video_width": 3840, "video_height": 2160, "duration": 7116, "size": 13_000_000_000},
        }
        main.core.episodes.update(sid, -1, 1, title="给阿嬷的情书")

        # In a shared (unscoped) directory, a title-less file must NOT be adopted.
        with patch.object(main, "QUARK", cloud):
            await main._reconcile_subscription_files(sid, target, movie_dir, False)
        self.assertEqual(main.core.episodes.get(sid, -1, 1)["state"], "missing")

        # In the movie's dedicated (scoped) directory, the 4K release file IS recognized (skipping trailer/clip/wrong-year).
        with patch.object(main, "QUARK", cloud):
            await main._reconcile_subscription_files(sid, target, movie_dir, True)
        ep = main.core.episodes.get(sid, -1, 1)
        self.assertEqual((ep["state"], ep["file_id"], ep["resolution"]), ("saved", "real-4k", 2160))

    async def test_ai_settings_are_authenticated_and_do_not_return_stored_key(self):
        forbidden = await self.client.get("settings/ai", headers={"X-API-Key": "anything"})
        self.assertEqual(forbidden.status_code, 401)
        body = {
            "profiles": [{
                "id": "custom", "name": "Custom", "provider": "custom",
                "protocol": "openai_chat", "base_url": "http://localhost:11434/v1",
                "model": "test-model", "api_key": "synthetic-example-key",
            }],
            "primary_id": "custom", "fallback_ids": [],
        }
        saved = await self.client.put("settings/ai", headers=self.auth, json=body)
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json()["profiles"][0]["api_key_set"])
        self.assertNotIn("synthetic-example-key", saved.text)
        loaded = await self.client.get("settings/ai", headers=self.auth)
        self.assertEqual(loaded.json(), saved.json())
        invalid = await self.client.put("settings/ai", headers=self.auth, json={
            **body, "profiles": [{**body["profiles"][0], "protocol": "invalid"}],
        })
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("synthetic-example-key", invalid.text)
        with patch.object(main.ai, "_request_text", new_callable=AsyncMock, return_value='{"ok":true}') as probe:
            profile = {key: value for key, value in body["profiles"][0].items() if key != "api_key"}
            tested = await self.client.post("settings/ai/test", headers=self.auth, json=profile)
        self.assertEqual(tested.status_code, 200)
        self.assertEqual(probe.call_args.args[0].api_key.get_secret_value(), "synthetic-example-key")

    async def test_ai_model_list_fetches_models_before_a_profile_exists(self):
        route = "settings/ai/models"
        key = "synthetic-list-key"
        body = {
            "protocol": "openai_responses",
            "base_url": "https://relay.example/gateway/v1/responses/",
            "api_key": key,
        }
        unauthorized = await self.client.post(route, json=body)
        self.assertEqual(unauthorized.status_code, 401)

        def upstream(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(str(request.url), "https://relay.example/gateway/v1/models")
            self.assertEqual(request.headers["authorization"], f"Bearer {key}")
            return httpx.Response(200, json={
                "object": "list",
                "data": [
                    {"id": name, "object": "model", "created": 1, "owned_by": "example"}
                    for name in ("z-model", "team/a-model", "z-model")
                ],
            })

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            response = await self.client.post(route, headers=self.auth, json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"models": ["team/a-model", "z-model"]})
        self.assertIsNone(main.core.get_setting(main.ai.CONFIG_KEY))

    async def test_ai_model_list_reuses_saved_key_for_the_same_origin(self):
        key = "synthetic-saved-list-key"
        main.core.set_setting(main.ai.CONFIG_KEY, {
            "profiles": [{
                "id": "example", "name": "Example", "provider": "deepseek",
                "protocol": "openai_chat", "base_url": "https://deepseek.example/chat/completions",
                "model": "example-model", "api_key": key,
            }],
        })
        body = {"id": "example", "protocol": "openai_chat",
                "base_url": "https://deepseek.example/chat/completions"}
        route = "settings/ai/models"
        changed = await self.client.post(
            route, headers=self.auth, json={**body, "base_url": "https://new.example/v1"},
        )
        self.assertEqual(changed.status_code, 422)
        self.assertNotIn(key, changed.text)

        def upstream(request):
            self.assertEqual(str(request.url), "https://deepseek.example/models")
            self.assertEqual(request.headers["authorization"], f"Bearer {key}")
            return httpx.Response(403, json={"error": {"message": f"Rejected {key}"}})

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            denied = await self.client.post(route, headers=self.auth, json=body)
        self.assertEqual(denied.status_code, 502)
        self.assertIn("API Key", denied.json()["message"])
        self.assertNotIn(key, denied.text)

    async def test_ai_model_list_reads_both_native_provider_pages(self):
        key = "synthetic-native-list-key"
        cases = (
            (
                {"protocol": "anthropic", "base_url": "https://claude.example"},
                "/v1/models", "after_id", "claude-one", "x-api-key",
                [
                    {"data": [{"id": "claude-one"}], "has_more": True, "last_id": "claude-one"},
                    {"data": [{"id": "claude-two"}], "has_more": False, "last_id": "claude-two"},
                ],
                ["claude-one", "claude-two"],
            ),
            (
                {"protocol": "gemini", "base_url": "https://gemini.example/v1beta/models"},
                "/v1beta/models", "pageToken", "next-page", "x-goog-api-key",
                [
                    {"models": [
                        {"name": "models/gemini-one", "supportedGenerationMethods": ["generateContent"]},
                        {"name": "models/embedding", "supportedGenerationMethods": ["embedContent"]},
                    ], "nextPageToken": "next-page"},
                    {"models": [
                        {"name": "models/gemini-two", "supportedGenerationMethods": ["generateContent"]},
                    ]},
                ],
                ["gemini-one", "gemini-two"],
            ),
        )
        for body, path, cursor, second_page, header, pages, expected in cases:
            with self.subTest(protocol=body["protocol"]):
                def upstream(request):
                    self.assertEqual(request.method, "GET")
                    self.assertEqual(request.url.path, path)
                    self.assertEqual(request.headers[header], key)
                    if header == "x-api-key":
                        self.assertEqual(request.headers["anthropic-version"], "2023-06-01")
                    token = request.url.params.get(cursor)
                    self.assertIn(token, (None, second_page))
                    return httpx.Response(200, json=pages[token is not None])

                with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
                    response = await self.client.post(
                        "settings/ai/models", headers=self.auth, json={**body, "api_key": key},
                    )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["models"], expected)

    async def test_watermark_mark_checks_the_current_file_id(self):
        sid = main.core.add_subscribe("Sample", season=1)
        main.core.episodes.update(
            sid, 1, 3, state="saved", file_id="current", resolution=1080, watermark="unknown",
        )
        url = f"subscribe/{sid}/episodes/1/3"
        stale = await self.client.patch(url, headers=self.auth, json={
            "file_id": "previous", "watermark": "watermarked",
        })
        self.assertEqual(stale.status_code, 409)
        marked = await self.client.patch(url, headers=self.auth, json={
            "file_id": "current", "watermark": "watermarked",
        })
        self.assertEqual(marked.status_code, 200)
        self.assertEqual(marked.json()["watermark"], "watermarked")
        rows = (await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)).json()["items"]
        self.assertEqual(rows[0]["episode_number"], 3)
        self.assertEqual(rows[0]["watermark"], "watermarked")

    async def test_malformed_ai_profiles_do_not_expose_keys_when_app_is_mounted(self):
        parent = FastAPI()
        parent.mount("/cloud", main.app)
        profile = {
            "provider": "custom", "protocol": "openai_chat", "base_url": "https://mock.example/v1",
            "model": "mock", "api_key": "synthetic-invalid-profile-key",
        }
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=parent), base_url="http://test") as client:
            for method, route, body in (
                ("PUT", "settings/ai", {"profiles": [profile]}),
                ("POST", "settings/ai/test", profile),
                ("POST", "settings/ai/models", {**profile, "protocol": "invalid"}),
            ):
                response = await client.request(method, f"/cloud/api/v1/{route}", headers=self.auth, json=body)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(profile["api_key"], response.text)

    async def test_subscribe_wakes_background_worker(self):
        called = asyncio.Event()

        async def finish(job):
            called.set()
            return "pending", "", None

        with patch.object(main, "run_subscribe", side_effect=finish):
            async with main.lifespan(main.app):
                response = await self.client.post("subscribe", headers=self.auth, json={"keyword": "Wake Sample"})
                self.assertEqual(response.json()["transfer_status"], "queued")
                await asyncio.wait_for(called.wait(), timeout=1)

    async def test_history_lists_existing_cloud_episodes_once_without_a_transfer(self):
        response = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "Existing Series", "tmdb_id": 43, "season": 3,
        })
        sid = response.json()["sub_id"]
        directory = main.core.get_subscribe(sid)["save_dir"]
        cloud = SubscriptionCloud()
        cloud.folders[directory] = {
            f"existing-{number}": cloud.source(f"existing-{number}", f"1080P 无水印 S03E{number:02d}.mkv")
            for number in (1, 2)
        }
        metadata = {"episodes": [
            {"episode_number": number, "name": f"Episode {number}", "air_date": "2024-01-01"}
            for number in (1, 2)
        ]}
        with (
            patch.object(main, "QUARK", cloud),
            patch.object(main.TMDB, "detail", new_callable=AsyncMock, return_value={"title": "Existing Series"}),
            patch.object(main.TMDB, "season_detail", new_callable=AsyncMock, return_value=metadata),
        ):
            await main.run_claimed_subscription(main.core.claim_subscribe())
            await self.client.post(f"subscribe/{sid}/run", headers=self.auth)
            await main.run_claimed_subscription(main.core.claim_subscribe())

        result = await self.client.get("history", headers=self.auth)
        items = [item for item in result.json()["items"] if item["subscribe_id"] == sid]
        self.assertEqual([(item["title"], item["status"], item["url"]) for item in items], [
            ("Existing Series 第三季", "existing", ""),
        ])
        self.assertIn("2 集", items[0]["errmsg"])
        self.assertTrue(all(item["subscribe_id"] != sid for item in main.core.list_tasks()))
        self.assertEqual(cloud.saved, [])
        await self.client.delete(f"subscribe/{sid}", headers=self.auth)
        result = await self.client.get("history", headers=self.auth)
        self.assertIn(items[0], result.json()["items"])

    async def test_history_backfill_preserves_legacy_records_and_only_adds_confirmed_files(self):
        sid = main.core.add_subscribe("Backfill Series", season=4)
        share = "https://pan.quark.cn/s/backfill-sample"
        for number in (1, 2, 3):
            main.core.episodes.update(
                sid, 4, number, state="saved" if number < 3 else "transferring", file_id=f"found-{number}",
                file_name=f"S04E{number:02d}.mkv", source_url=share,
            )
        main.core.episodes.update(sid, 4, 4, state="saved", file_id="existing-4", file_name="S04E04.mkv")
        main.core.episodes.update(sid, 4, 5, state="saved", file_id="existing-5", file_name="S04E05.mkv")
        old = main.core.add_task(share, "", "Old history title", "subscribe", sid)
        main.core.update_task(old, "success", "已确认入库：S04E01.mkv")
        for _ in range(2):
            main.core._backfill_subscription_history()

        result = await self.client.get("history", headers=self.auth)
        items = [item for item in result.json()["items"] if item["subscribe_id"] == sid]
        self.assertEqual(len(items), 3)
        self.assertIn(old, {item["id"] for item in items})
        self.assertEqual({item["url"] for item in items if item["status"] == "success"}, {share})
        self.assertIn("S04E02", next(item["title"] for item in items if item["status"] == "success" and item["id"] != old))
        self.assertIn("2 集", next(item["errmsg"] for item in items if item["status"] == "existing"))

    async def test_click_combines_shares_and_rerun_replaces_only_marked_episode(self):
        main.core.set_setting(main.ai.CONFIG_KEY, {
            "profiles": [{
                "id": "fake", "name": "Fake", "provider": "custom", "protocol": "openai_chat",
                "base_url": "https://mock.example/v1", "model": "mock",
            }],
            "primary_id": "fake", "fallback_ids": [],
        })
        cloud = SubscriptionCloud()
        response = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "Series Sample", "tmdb_id": 42, "season": 2,
        })
        sid = response.json()["sub_id"]
        directory = "/影视/电视剧/Series Sample/Season 02"

        async def model_reply(profile, prompt, text, timeout):
            content = json.loads(text)
            if "candidates" not in content:
                self.assertEqual(content["title"], "Series Sample")
                return '{"queries":["Series Sample Season 2"]}'
            return json.dumps({"matches": [{
                "candidate_id": item["id"],
                "episode": int(re.search(r"E(\d+)", item["file_name"])[1]),
                "confidence": "high",
            } for item in content["candidates"]]})

        async def links(*args):
            return {"merged_by_type": {"quark": [
                {"url": f"https://pan.quark.cn/s/{share}", "note": "Series Sample Season 2"}
                for share in cloud.shares
            ]}}

        metadata = {"episodes": [
            {"episode_number": number, "name": f"Episode {number}", "air_date": "2024-01-01"}
            for number in (1, 2, 3)
        ]}
        with (
            patch.object(main, "QUARK", cloud),
            patch.object(main.PANSOU, "search", side_effect=links),
            patch.object(main.ai, "_request_text", side_effect=model_reply),
            patch.object(main.TMDB, "detail", new_callable=AsyncMock, return_value={"title": "Series Sample"}),
            patch.object(main.TMDB, "season_detail", new_callable=AsyncMock, return_value=metadata),
        ):
            await main.run_claimed_subscription(main.core.claim_subscribe())
            rows = (await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)).json()
            self.assertEqual(rows["transfer_status"], "partial")
            self.assertEqual([(row["state"], row["watermark"]) for row in rows["items"]], [
                ("saved", "clean"), ("saved", "unknown"), ("missing", "unknown"),
            ])
            old = rows["items"][1]["file_id"]
            first = rows["items"][0]["file_id"]
            updated = await self.client.patch(f"subscribe/{sid}/episodes/2/2", headers=self.auth, json={
                "file_id": old, "watermark": "watermarked",
            })
            self.assertEqual(updated.status_code, 200)
            cloud.shares["new"] = {"0": [
                cloud.source("c2", "2160P 无水印 S02E02.mkv"),
                cloud.source("c3", "1080P 无水印 S02E03.mkv"),
            ]}
            rerun = await self.client.post(f"subscribe/{sid}/run", headers=self.auth)
            self.assertTrue(rerun.json()["queued"])
            await main.run_claimed_subscription(main.core.claim_subscribe())
            rows = (await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)).json()
            self.assertEqual(rows["transfer_status"], "success")
            self.assertEqual([row["watermark"] for row in rows["items"]], ["clean", "clean", "clean"])
            self.assertEqual(rows["items"][0]["file_id"], first)
            self.assertNotIn(old, cloud.folders[directory])
            self.assertEqual(len(cloud.folders[directory]), 3)
            self.assertIn(("a", "nested", "a1"), cloud.saved)
            self.assertEqual(cloud.deleted_files, [old])
            history = (await self.client.get("history", headers=self.auth)).json()["items"]
            same_share = [item for item in history
                          if item["subscribe_id"] == sid and item["url"] == "https://pan.quark.cn/s/new"]
            self.assertEqual(len(same_share), 2)
            self.assertEqual({item["status"] for item in same_share}, {"success"})
            self.assertEqual({item["title"].rsplit(" ", 1)[-1] for item in same_share}, {"S02E02", "S02E03"})
            ep2_hist = next(item for item in same_share if item["title"].endswith("S02E02"))
            self.assertEqual(ep2_hist["original_name"], "2160P 无水印 S02E02.mkv")
            self.assertEqual(ep2_hist["filename"], "Series Sample - S02E02.mkv")
            self.assertEqual(ep2_hist["target_path"], f"{directory}/Series Sample - S02E02.mkv")
            self.assertEqual(ep2_hist["source_title"], "Series Sample Season 2")
            self.assertEqual(ep2_hist["resolution"], 2160)
            self.assertEqual(ep2_hist["action"], "upgrade")
            self.assertIn("原名：2160P 无水印 S02E02.mkv → 改名：Series Sample - S02E02.mkv", ep2_hist["errmsg"])
            self.assertIn(f"路径：{directory}/Series Sample - S02E02.mkv", ep2_hist["errmsg"])
            self.assertTrue(main.core.task_exists(same_share[0]["url"]))
            self.assertIsNone(main.core.add_task(same_share[0]["url"], "", "Same share", "manual"))

    async def test_episodes_sync_and_file_manager_rename_delete_keep_subscription_in_sync(self):
        save_dir = "/影视/电视剧/后会友期 (2026)/Season 01"
        sid = main.core.add_subscribe("后会友期 第一季", save_dir=save_dir, season=1, year="2026")
        main.core.episodes.update(
            sid, 1, 1, recognized_at=1000.0, state="saved", file_id="fid-1",
            file_name="2026.10.22-第一期-4K.mkv", target_dir=save_dir, resolution=2160,
        )
        main.core.episodes.update(
            sid, 1, 2, recognized_at=1000.0, state="saved", file_id="fid-2",
            file_name="2026.10.22-第二期-4K.mkv", target_dir=save_dir, resolution=2160,
        )

        # 1. GET /subscribe/{sid}/episodes?sync=true syncs externally renamed files from Quark.
        cloud = SubscriptionCloud()
        cloud.folders[save_dir] = {
            "fid-1": {"fid": "fid-1", "file_name": "后会友期 (2026) - S01E01.mkv", "size": 7000},
            "fid-2": {"fid": "fid-2", "file_name": "后会友期 (2026) - S01E02.mkv", "size": 8000},
        }
        with patch.object(main, "QUARK", cloud):
            resp = await self.client.get(f"subscribe/{sid}/episodes?sync=true", headers=self.auth)
        self.assertEqual(resp.status_code, 200)
        by_ep = {item["episode_number"]: item for item in resp.json()["items"]}
        self.assertEqual(by_ep[1]["file_name"], "后会友期 (2026) - S01E01.mkv")
        self.assertEqual(by_ep[2]["file_name"], "后会友期 (2026) - S01E02.mkv")
        self.assertEqual(by_ep[1]["resolution"], 2160)
        hist = {
            row[0] for row in main.core._conn.execute(
                "SELECT filename FROM subscription_history WHERE subscribe_id=?", (sid,),
            ).fetchall()
        }
        self.assertEqual(hist, {"后会友期 (2026) - S01E01.mkv", "后会友期 (2026) - S01E02.mkv"})

        # 2. Manual file-manager rename & delete keep subscription_episode updated immediately.
        with (
            patch.object(main.OL, "rename", new_callable=AsyncMock),
            patch.object(main.OL, "remove", new_callable=AsyncMock),
        ):
            r1 = await self.client.post("files/rename", headers=self.auth, json={
                "path": f"/Quake{save_dir}/后会友期 (2026) - S01E01.mkv",
                "name": "后会友期 (2026) - S01E01.4K.mkv",
            })
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(main.core.episodes.get(sid, 1, 1)["file_name"], "后会友期 (2026) - S01E01.4K.mkv")

            r2 = await self.client.post("files/delete", headers=self.auth, json={
                "path": f"/Quake{save_dir}/后会友期 (2026) - S01E02.mkv",
            })
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(main.core.episodes.get(sid, 1, 2)["state"], "missing")
            self.assertEqual(main.core.episodes.get(sid, 1, 2)["file_name"], "")

    async def test_multi_episode_same_share_uses_batch_transfer_end_to_end(self):
        main.core.set_setting(main.ai.CONFIG_KEY, {
            "profiles": [{
                "id": "fake", "name": "Fake", "provider": "custom", "protocol": "openai_chat",
                "base_url": "https://mock.example/v1", "model": "mock",
            }],
            "primary_id": "fake", "fallback_ids": [],
        })
        cloud = SubscriptionCloud()
        cloud.shares = {
            "pack": {
                "0": [
                    cloud.source("p1", "4K 无水印 S02E01.mkv"),
                    cloud.source("p2", "4K 无水印 S02E02.mkv"),
                    cloud.source("p3", "4K 无水印 S02E03.mkv"),
                ],
            },
        }
        batch_saves = []

        async def multi_share_save(share, token, fids, tokens, directory, pdir_fid):
            batch_saves.append((share, list(fids), pdir_fid))
            copied_fids = []
            for fid in fids:
                source = next(item for item in cloud.shares[share][pdir_fid] if item["fid"] == fid)
                copied = f"copy-{fid}"
                cloud.folders[directory][copied] = {**source, "fid": copied}
                copied_fids.append(copied)
            task_key = ",".join(fids)
            cloud.tasks[task_key] = copied_fids
            return task_key

        async def multi_task_info(task):
            val = cloud.tasks[task]
            return {"status": 2, "save_as": {"save_as_top_fids": val if isinstance(val, list) else [val]}}

        cloud.share_save = multi_share_save
        cloud.task_info = multi_task_info

        response = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "Batch Show", "tmdb_id": 99, "season": 2,
        })
        sid = response.json()["sub_id"]
        metadata = {"episodes": [
            {"episode_number": number, "name": f"Episode {number}", "air_date": "2025-01-01"}
            for number in (1, 2, 3)
        ]}

        async def links(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/pack", "note": "Batch Show Season 2 4K 无水印"},
            ]}}

        async def model_reply(profile, prompt, text, timeout):
            return '{"queries":[]}'

        with (
            patch.object(main, "QUARK", cloud),
            patch.object(main.PANSOU, "search", side_effect=links),
            patch.object(main.ai, "_request_text", side_effect=model_reply),
            patch.object(main.TMDB, "detail", new_callable=AsyncMock, return_value={"title": "Batch Show"}),
            patch.object(main.TMDB, "season_detail", new_callable=AsyncMock, return_value=metadata),
        ):
            await main.run_claimed_subscription(main.core.claim_subscribe())

        # All 3 episodes from share "pack" were saved in a SINGLE batch share_save call!
        self.assertEqual(batch_saves, [("pack", ["p1", "p2", "p3"], "0")])
        rows = (await self.client.get(f"subscribe/{sid}/episodes", headers=self.auth)).json()
        self.assertEqual(rows["transfer_status"], "success")
        self.assertEqual([row["state"] for row in rows["items"]], ["saved", "saved", "saved"])

    async def test_stale_out_of_schedule_episodes_are_pruned_on_sync_and_run(self):
        from datetime import date, timedelta

        save_dir = "/影视/电视剧/现在就出发 (2023)/Season 04"
        cloud = SubscriptionCloud()
        cloud.folders[save_dir] = {
            f"fid-{n}": {
                "fid": f"fid-{n}",
                "file_name": f"现在就出发 (2023) - S04E{n:02d}.mp4",
                "size": 6_000_000_000,
                "video_width": 3840,
                "video_height": 2160,
            }
            for n in range(1, 33)
        }
        # Build TMDB season 4 payload mimicking real data: 20 real aired episodes plus 31
        # interleaved and trailing blanked generic stubs (E21..E51).
        base_day = date(2026, 10, 10)
        raw_tmdb_episodes = []
        interleaved_stubs = [
            [47, 22, 26], [36, 37, 21], [27, 31, 32], [41, 42, 46], [23, 24, 25],
            [28, 29, 30], [33, 34, 35], [38, 39, 40], [43, 44, 45], [48, 49, 50, 51],
        ]
        for idx in range(10):
            ep_a = idx * 2 + 1
            ep_b = idx * 2 + 2
            day_a = (base_day + timedelta(days=idx * 7)).isoformat()
            day_b = (base_day + timedelta(days=idx * 7 + 1)).isoformat()
            raw_tmdb_episodes.append({
                "episode_number": ep_a, "name": f"第{idx + 1}期上：正片",
                "air_date": day_a, "overview": "", "runtime": 90, "episode_type": "standard",
            })
            raw_tmdb_episodes.append({
                "episode_number": ep_b, "name": f"第{idx + 1}期下：正片",
                "air_date": day_b, "overview": "", "runtime": 90, "episode_type": "standard",
            })
            for stub_no in interleaved_stubs[idx]:
                raw_tmdb_episodes.append({
                    "episode_number": stub_no, "name": f"第 {stub_no} 集",
                    "air_date": "", "overview": "", "runtime": 0,
                    "episode_type": "finale" if stub_no == 46 else "standard",
                })
        tmdb_metadata = {"season_number": 4, "episodes": raw_tmdb_episodes}

        def seed_stale_subscription() -> int:
            sid = main.core.add_subscribe(
                "现在就出发 第四季", tmdb_id=231620, media_type="tv", season=4,
                year="2023", save_dir=save_dir, transfer_status="success", new_count=32,
            )
            for n in range(1, 21):
                main.core.episodes.update(
                    sid, 4, n, title=f"第{(n + 1) // 2}期{'上' if n % 2 else '下'}：正片",
                    air_date=(base_day + timedelta(days=((n - 1) // 2) * 7 + ((n - 1) % 2))).isoformat(),
                    state="saved", file_id=f"fid-{n}", file_name=f"现在就出发 (2023) - S04E{n:02d}.mp4",
                    target_dir=save_dir, resolution=2160, watermark="unknown",
                )
            for n in range(21, 33):
                main.core.episodes.update(
                    sid, 4, n, title=f"第{n - 20}期加更", air_date="2026-10-12",
                    state="saved", file_id=f"fid-{n}", file_name=f"现在就出发 (2023) - S04E{n:02d}.mp4",
                    target_dir=save_dir, resolution=2160, watermark="unknown",
                )
            for n in range(33, 52):
                main.core.episodes.update(sid, 4, n, title=f"第{n - 32}期花絮特辑", air_date="")
            return sid

        self.addCleanup(main.core.set_setting, "tmdb_api_key", "")
        main.core.set_setting("tmdb_api_key", "fake-tmdb-key")

        # 1) Opening episode details (?sync=true) prunes stale 21..51 immediately.
        sid_sync = seed_stale_subscription()
        before = main.core.get_subscribe(sid_sync)
        self.assertEqual(before["episode_counts"], {"saved": 32, "expected": 51, "watermarked": 0})
        self.assertEqual(before["transfer_status"], "partial")

        with (
            patch.object(main, "QUARK", cloud),
            patch.object(main.TMDB, "detail", new_callable=AsyncMock, return_value={"title": "现在就出发", "year": "2023"}),
            patch.object(main.TMDB, "season_detail", new_callable=AsyncMock, return_value=tmdb_metadata),
        ):
            synced = (await self.client.get(f"subscribe/{sid_sync}/episodes?sync=true", headers=self.auth)).json()
        self.assertEqual(synced["episode_counts"], {"saved": 20, "expected": 20, "watermarked": 0})
        self.assertEqual(synced["transfer_status"], "success")
        self.assertEqual(len(synced["items"]), 20)
        self.assertEqual([item["episode_number"] for item in synced["items"]], list(range(1, 21)))
        self.assertEqual(main.core.get_subscribe(sid_sync)["new_count"], 20)

        # 2) Running a subscription job also prunes stale 21..51 and updates counts cleanly.
        sid_run = seed_stale_subscription()
        main.core.queue_subscribe(sid_run)
        job = main.core.claim_subscribe()
        self.assertEqual(job["id"], sid_run)
        with (
            patch.object(main, "QUARK", cloud),
            patch.object(main.TMDB, "detail", new_callable=AsyncMock, return_value={"title": "现在就出发", "year": "2023"}),
            patch.object(main.TMDB, "season_detail", new_callable=AsyncMock, return_value=tmdb_metadata),
        ):
            await main.run_claimed_subscription(job)
        after_run = (await self.client.get(f"subscribe/{sid_run}/episodes", headers=self.auth)).json()
        self.assertEqual(after_run["episode_counts"], {"saved": 20, "expected": 20, "watermarked": 0})
        self.assertEqual(after_run["transfer_status"], "success")
        self.assertEqual(len(after_run["items"]), 20)
        self.assertEqual(main.core.get_subscribe(sid_run)["new_count"], 20)

    def test_tmdb_cleaning_and_airing_boundaries(self):
        from datetime import date, timedelta

        # 1) Editorial notice pseudo-episode and undated extra inside a dated season.
        dated_with_junk = [
            {"episode_number": 1, "name": "第1期上", "air_date": "2025-10-10", "runtime": 90},
            {"episode_number": 2, "name": "第1期下", "air_date": "2025-10-11", "runtime": 90},
            {"episode_number": 43, "name": "第1期花絮特辑", "air_date": ""},
            {"episode_number": 100, "name": "请不要添加单纯重复剪辑的《游戏纯享》《特辑》《超长花絮》请看讨论区", "air_date": ""},
        ]
        annotated = main.annotate_season_episodes(dated_with_junk)
        self.assertEqual([e["episode_number"] for e in annotated], [1, 2, 43])
        self.assertEqual([e["episode_number"] for e in annotated if e["aired"]], [1, 2])

        # 2) Finished season with finale + trailing blank stubs drops trailing stubs.
        finished_season = [
            {"episode_number": 1, "name": "第1期", "air_date": "2025-04-12", "runtime": 80, "episode_type": "standard"},
            {"episode_number": 2, "name": "收官", "air_date": "2025-06-29", "runtime": 88, "episode_type": "finale"},
            {"episode_number": 3, "name": "第 3 集", "air_date": "", "overview": "", "runtime": 0},
            {"episode_number": 4, "name": "第 4 集", "air_date": "", "overview": "", "runtime": 0},
        ]
        cleaned_finished = main.clean_tmdb_episodes(finished_season, today=date(2026, 12, 19))
        self.assertEqual([e["episode_number"] for e in cleaned_finished], [1, 2])

        # 3) Legacy cartoon with only E01 air_date and custom titles on E02..E05 keeps all aired.
        legacy_cartoon = [
            {"episode_number": 1, "name": "玉米", "air_date": "2016-10-14"},
            {"episode_number": 2, "name": "向日葵", "air_date": ""},
            {"episode_number": 3, "name": "树", "air_date": ""},
        ]
        annotated_cartoon = main.annotate_season_episodes(legacy_cartoon)
        self.assertEqual([e["episode_number"] for e in annotated_cartoon if e["aired"]], [1, 2, 3])

        # 4) Actively airing drama preserves contiguous trailing unscheduled placeholders as unaired.
        today = date.today()
        airing_show = [
            {"episode_number": 1, "name": "第一集：启程", "air_date": (today - timedelta(days=2)).isoformat(), "runtime": 45},
            {"episode_number": 2, "name": "第二集：相遇", "air_date": (today - timedelta(days=1)).isoformat(), "runtime": 45},
            {"episode_number": 3, "name": "第 3 集", "air_date": "", "overview": "", "runtime": 0},
            {"episode_number": 4, "name": "第 4 集", "air_date": "", "overview": "", "runtime": 0},
        ]
        annotated_airing = main.annotate_season_episodes(airing_show)
        self.assertEqual([e["episode_number"] for e in annotated_airing], [1, 2, 3, 4])
        self.assertEqual([e["episode_number"] for e in annotated_airing if e["aired"]], [1, 2])

    def test_subscription_result_downgrades_incomplete_success_to_partial(self):
        self.assertEqual(main.core.subscription_result("success", "", 32, 51), ("partial", ""))
        self.assertEqual(main.core.subscription_result("success", "", 20, 20), ("success", ""))
        self.assertEqual(main.core.subscription_result("success", "", 0, 1), ("success", ""))


class SubscriptionCloud:
    def __init__(self):
        self.shares = {
            "a": {
                "0": [{"fid": "nested", "file_name": "4K60FPS 无水印", "dir": True}],
                "nested": [self.source("a1", "S02E01.mkv")],
            },
            "b": {"0": [self.source("b2", "1080P S02E02.mkv"), self.source("b3", "720P 无水印 S02E03.mkv")]},
        }
        self.folders = {}
        self.saved = []
        self.deleted_files = []
        self.tasks = {}

    @staticmethod
    def source(fid, name):
        return {"fid": fid, "file_name": name, "size": 200, "share_fid_token": f"token-{fid}"}

    async def share_token(self, share, pwd):
        return f"token-{share}"

    async def share_detail(self, share, token, parent):
        return self.shares[share][parent]

    async def resolve_fid(self, path, create=False):
        self.folders.setdefault(path, {})
        return path

    async def mkdir(self, parent, name):
        self.folders[name] = {}
        return name

    async def share_save(self, share, token, fids, tokens, directory, pdir_fid):
        fid, = fids
        self.saved.append((share, pdir_fid, fid))
        source = next(item for item in self.shares[share][pdir_fid] if item["fid"] == fid)
        copied = f"copy-{fid}"
        self.folders[directory][copied] = {**source, "fid": copied}
        self.tasks[fid] = copied
        return fid

    async def task_info(self, task):
        return {"status": 2, "save_as": {"save_as_top_fids": [self.tasks[task]]}}

    async def ls(self, directory):
        return [dict(item) for item in self.folders[directory].values()]

    async def rename(self, fid, name):
        for folder in self.folders.values():
            if fid in folder:
                folder[fid]["file_name"] = name
                return
        raise KeyError(fid)

    async def start_move(self, fids, target):
        for fid in fids:
            folder = next(folder for folder in self.folders.values() if fid in folder)
            self.folders[target][fid] = folder.pop(fid)

    async def delete(self, fids):
        for fid in fids:
            if fid in self.folders:
                self.folders.pop(fid)
                continue
            self.deleted_files.append(fid)
            folder = next(folder for folder in self.folders.values() if fid in folder)
            del folder[fid]
        return True
