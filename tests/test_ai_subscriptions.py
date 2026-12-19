import asyncio
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch

import httpx

from app import ai
from app.ai import AIUnavailable
from app.ai_subscriptions import MediaTarget, discover, quality, split_subscription_title
from app.subscription_state import EpisodeStore


class SearchModel:
    async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
        if "candidates" not in payload:
            return schema.model_validate({"queries": ["演出 第二季 4K"]})
        matches = []
        for item in payload["candidates"]:
            filename = item["file_name"]
            if filename.endswith(("E01.mkv", "E02.mkv")):
                matches.append({
                    "candidate_id": item["id"], "episode": int(filename[-6:-4]),
                    "confidence": "high",
                })
        result = schema.model_validate({"matches": matches})
        if validate:
            validate(result)
        return result


class PanSouFixture:
    async def search(self, query, types, include, exclude):
        self.filters = (include, exclude)
        return {"merged_by_type": {"quark": [
            {"url": "https://pan.quark.cn/s/aaa", "title": "演出 第2季"},
            {"url": "https://pan.quark.cn/s/bbb", "title": "演出 第二季"},
        ]}}


class QuarkShareFixture:
    async def share_token(self, share_id, passcode):
        return f"token-{share_id}"

    async def share_detail(self, share_id, token, folder):
        if share_id == "aaa":
            return {
                "0": [{"fid": "d1", "file_name": "S01-S04", "dir": True}],
                "d1": [{"fid": "d2", "file_name": "第二层", "dir": True}],
                "d2": [{"fid": "d3", "file_name": "第三层", "dir": True}],
                "d3": [{"fid": "d4", "file_name": "4K60FPS 无水印", "dir": True}],
                "d4": [{"fid": "a1", "file_name": "S02E01.mkv", "share_fid_token": "a-token"}],
            }[folder]
        return [
            {"fid": "b1", "file_name": "1080P 有水印 S02E01.mkv", "share_fid_token": "b1-token"},
            {"fid": "b2", "file_name": "1080P 带水印 S02E02.mkv", "share_fid_token": "b2-token"},
            {"fid": "b3", "file_name": "720P 无水印 S02E02.mkv", "share_fid_token": "b3-token"},
            {"fid": "b4", "file_name": "4K 无水印 S03E02.mkv", "share_fid_token": "b4-token"},
        ]


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_matches_dated_episodes_locally_and_drops_other_broadcast_years(self):
        class QueryOnlyModel:
            async def generate(self, prompt, payload, schema, **kwargs):
                if "candidates" in payload:
                    raise AssertionError("Dated episodes should not need AI matching")
                return schema.model_validate({"queries": []})

        cloud = QuarkShareFixture()

        async def files(share, token, folder):
            if share == "aaa":
                return [
                    {"fid": f"other-{number}", "file_name": f"2026.01.10_0110期_4K 无水印_{number}.mkv",
                     "share_fid_token": "x"} for number in range(60)
                ] + [{"fid": "one", "file_name": "2022.01.08_0108期_4K 无水印.mkv", "share_fid_token": "x"}]
            return [{"fid": "two", "file_name": "20220115_0115期_1080P 有水印.mkv", "share_fid_token": "y"}]

        cloud.share_detail = files
        target = MediaTarget("演出", "2022", "tv", 2, (
            {"episode_number": 1, "name": "20220108期：第一场", "air_date": "2022-01-08"},
            {"episode_number": 2, "name": "20220115期：第二场", "air_date": "2022-01-15"},
        ))
        result = await discover(PanSouFixture(), cloud, QueryOnlyModel(), target, {1, 2}, include=[], exclude=[])
        self.assertEqual({number: files[0].file_id for number, files in result.choices.items()}, {1: "one", 2: "two"})

    async def test_pan_sou_can_start_before_query_model_finishes(self):
        searched = asyncio.Event()
        source = PanSouFixture()
        original = source.search

        async def search(*args):
            searched.set()
            return await original(*args)

        class WaitingQueryModel(SearchModel):
            async def generate(self, prompt, payload, schema, **kwargs):
                if "candidates" not in payload:
                    await asyncio.wait_for(searched.wait(), timeout=1)
                return await super().generate(prompt, payload, schema, **kwargs)

        source.search = search
        target = MediaTarget("演出", "", "tv", 2)
        result = await discover(source, QuarkShareFixture(), WaitingQueryModel(), target, {1, 2}, include=[], exclude=[])
        self.assertEqual(set(result.choices), {1, 2})

    async def test_split_date_requires_the_episode_number_and_part_to_agree(self):
        class QueryOnlyModel:
            async def generate(self, prompt, payload, schema, **kwargs):
                if "candidates" in payload:
                    raise AssertionError("The part identifies the episode or rules out the file")
                return schema.model_validate({"queries": []})

        cloud = QuarkShareFixture()

        async def files(share, *args):
            return [
                {"fid": "misnumbered", "file_name": "2022.01.08 第1期下 S02E01 4K 无水印.mkv",
                 "share_fid_token": "x"},
                {"fid": "correct", "file_name": "20220108 第1期下 1080P.mkv", "share_fid_token": "y"},
            ] if share == "aaa" else []

        cloud.share_detail = files
        target = MediaTarget("演出", "", "tv", 2, (
            {"episode_number": 1, "name": "20220108期上：第一场", "air_date": "2022-01-08"},
            {"episode_number": 2, "name": "20220108期下：第二场", "air_date": "2022-01-08"},
        ))
        result = await discover(PanSouFixture(), cloud, QueryOnlyModel(), target, {1, 2}, include=[], exclude=[])
        self.assertEqual({number: files[0].file_id for number, files in result.choices.items()}, {2: "correct"})

    async def test_deadline_keeps_finished_matches_when_another_batch_stalls(self):
        class ParallelModel(SearchModel):
            async def generate(self, prompt, payload, schema, **kwargs):
                candidates = payload.get("candidates")
                if candidates:
                    if candidates[0]["file_name"].endswith("E26.mkv"):
                        second_started.set()
                        await asyncio.sleep(10)
                    await second_started.wait()
                return await super().generate(prompt, payload, schema, **kwargs)

        second_started = asyncio.Event()
        cloud = QuarkShareFixture()
        source = PanSouFixture()

        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/sample", "title": "演出"}]}}

        async def files(*args):
            return [{"fid": str(n), "file_name": f"1080P E{n:02d}.mkv", "share_fid_token": "x"}
                    for n in range(1, 27)]

        cloud.share_detail = files
        source.search = search
        start = asyncio.get_running_loop().time()
        progress = []
        result = await discover(
            source, cloud, ParallelModel(), MediaTarget("演出", "", "tv", 2), None, include=[], exclude=[],
            deadline=start + 0.15, progress=lambda *update: progress.append(update),
        )
        self.assertLess(asyncio.get_running_loop().time() - start, 1)
        self.assertEqual(set(result.choices), {1, 2})
        self.assertTrue(result.incomplete_reason)
        self.assertIn(("matching", 1, 2), progress)

    async def test_combines_deep_shares_and_ranks_each_episode(self):
        target = MediaTarget("演出", "2025", "tv", 2, (
            {"episode_number": 1, "name": "第一集"},
            {"episode_number": 2, "name": "第二集"},
        ))
        search = PanSouFixture()
        result = await discover(
            search, QuarkShareFixture(), SearchModel(), target, {1, 2},
            include=["国语"], exclude=["花絮"],
        )
        self.assertEqual(
            [(item.share_id, item.file_id, item.resolution, item.watermark)
             for item in (result.choices[1][0], result.choices[2][0])],
            [("aaa", "a1", 2160, "clean"), ("bbb", "b2", 1080, "watermarked")],
        )
        self.assertEqual([item.file_id for item in result.choices[2]], ["b2"])
        self.assertEqual(search.filters, (["国语"], ["花絮"]))

    def test_keyword_keeps_title_spaces_and_resolves_season(self):
        self.assertEqual(split_subscription_title("The Test Show 第十二季", -1), ("The Test Show", 12))
        self.assertEqual(split_subscription_title("现在就出发 第四季", 4), ("现在就出发", 4))

    def test_conflicting_watermark_labels_remain_unknown(self):
        self.assertEqual(
            quality({"file_name": "1080P 有台标无水印 S02E01.mkv"}, ("无水印",)),
            (1080, "unknown"),
        )

    def test_file_level_low_resolution_overrides_share_label(self):
        self.assertEqual(quality({"file_name": "S02E01.720p60fps.mkv"}, ("4K 无水印",)), (720, "clean"))

    async def test_explicit_wrong_season_rejected_but_split_episode_can_match(self):
        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/wrong", "title": "演出 第一季"},
                {"url": "https://pan.quark.cn/s/right?pwd=abcd", "title": "演出 Season 1-4",
                 "note": "提取码：abcd https://pan.quark.cn/s/right?pwd=abcd"},
            ]}}

        async def files(share, token, folder):
            if share == "wrong":
                return [{"fid": "wrong", "file_name": "1080P E08.mkv", "share_fid_token": "x"}]
            if folder == "0":
                return [{"fid": "season", "file_name": "第二季", "dir": True}]
            return [{"fid": "right", "file_name": "第4集（下） 1080p.mkv", "share_fid_token": "x"}]

        class SplitModel:
            async def generate(self_, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                candidate, = payload["candidates"]
                self.assertIn("第4集（下）", candidate["file_name"])
                self.assertNotIn("abcd", candidate["share_title"])
                self.assertNotIn("https://", candidate["share_title"])
                result = schema.model_validate({"matches": [
                    {"candidate_id": 1, "episode": 8, "confidence": "high"},
                ]})
                validate(result)
                return result

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        result = await discover(source, cloud, SplitModel(), MediaTarget("演出", "", "tv", 2), {8}, include=[], exclude=[])
        self.assertEqual([item.file_id for item in result.choices[8]], ["right"])

    async def test_preserves_first_batch_when_all_models_fail_on_later_batch(self):
        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/show", "title": "演出"}]}}

        async def files(*args):
            return [{"fid": str(number), "file_name": f"1080P E{number:02d}.mkv", "share_fid_token": "x"}
                    for number in range(1, 27)]

        class FailingLaterModel(SearchModel):
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if len(payload.get("candidates", [])) == 1:
                    raise AIUnavailable("AI 模型重试后仍未返回内容")
                return await super().generate(prompt, payload, schema, validate=validate)

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        result = await discover(source, cloud, FailingLaterModel(), MediaTarget("演出", "", "tv", 2), None, include=[], exclude=[])
        self.assertEqual(set(result.choices), {1, 2})
        self.assertEqual(result.ai_error, "AI 模型重试后仍未返回内容")

    async def test_invalid_model_reply_does_not_block_later_matches(self):
        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/show", "title": "演出"}]}}

        async def files(*args):
            return [{"fid": str(number), "file_name": f"1080P E{number:02d}.mkv", "share_fid_token": "x"}
                    for number in range(1, 27)]

        def reply(request):
            body = json.loads(request.content)
            payload = json.loads(body["messages"][-1]["content"])
            candidates = payload.get("candidates")
            if candidates is None:
                answer = '{"queries":[]}'
            elif candidates[0]["file_name"] == "1080P E01.mkv":
                answer = "Invalid model output"
            else:
                answer = '{"matches":[{"candidate_id":1,"episode":26,"confidence":"high"}]}'
            return httpx.Response(200, json={
                "choices": [{"message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
            })

        model = ai.AIClient({
            "primary_id": "mock",
            "profiles": [{
                "id": "mock", "provider": "custom", "name": "Fixture", "protocol": "openai_chat",
                "base_url": "https://mock.example/v1", "model": "fixture-model",
            }],
        })
        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=reply):
            result = await discover(source, cloud, model, MediaTarget("演出", "", "tv", 2), None, include=[], exclude=[])
        self.assertEqual(set(result.choices), {26})
        self.assertIsNone(result.ai_error)
        self.assertIn("无效结果", result.incomplete_reason)

    async def test_movie_matches_release_year_before_contacting_model(self):
        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/movie", "title": "A Sample Film"},
            ]}}

        async def files(*args):
            return [
                {"fid": "wrong", "file_name": "A Sample Film (2019) 2160P 无水印.mkv", "share_fid_token": "x"},
                {"fid": "right", "file_name": "A Sample Film (2025) 1080P.mkv", "share_fid_token": "y"},
            ]

        class MovieModel:
            async def generate(self_, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                candidate, = payload["candidates"]
                self.assertIn("2025", candidate["file_name"])
                result = schema.model_validate({"matches": [
                    {"candidate_id": 1, "episode": 1, "confidence": "high"},
                ]})
                validate(result)
                return result

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("A Sample Film", "2025", "movie", -1)
        result = await discover(source, cloud, MovieModel(), target, {1}, include=[], exclude=[])
        self.assertEqual([item.file_id for item in result.choices[1]], ["right"])

    def test_quark_native_metadata_and_mixed_bundle_resolution(self):
        self.assertEqual(
            quality({"file_name": "20261205 第9期上.mp4", "video_width": 3840, "video_height": 2160}),
            (2160, "unknown"),
        )
        self.assertEqual(
            quality({"file_name": "普通文件名.mp4", "video_max_resolution": "4k"}),
            (2160, "unknown"),
        )
        self.assertEqual(
            quality({"file_name": "普通文件名.mp4", "video_max_resolution": "super"}),
            (1080, "unknown"),
        )
        # Mixed headline 720P/1080P/4K must not poison unlabelled files inside.
        self.assertEqual(
            quality({"file_name": "E01.mp4"}, (), "热门剧 720P/1080P/4K 合集"),
            (None, "unknown"),
        )

    async def test_four_k_ranks_above_clean_1080p_and_gap_search_upgrades_and_fills(self):
        searched = []

        async def search(query, types, include, exclude):
            searched.append(query)
            if "S02E02" in query or "S02E03" in query or "第2集" in query or "第3集" in query:
                return {"merged_by_type": {"quark": [
                    {"url": "https://pan.quark.cn/s/gap", "title": "五哈 第2季"},
                ]}}
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/main", "title": "五哈 第2季"},
            ]}}

        async def files(share, token, folder):
            if share == "main":
                return [
                    {"fid": "e1-1080", "file_name": "S02E01 无水印.mkv", "video_width": 1920, "video_height": 1080,
                     "size": 1024**3, "share_fid_token": "t1"},
                    {"fid": "e1-4k", "file_name": "S02E01.mkv", "video_width": 3840, "video_height": 2160,
                     "fps": 60.0, "size": 4 * 1024**3, "share_fid_token": "t2"},
                    {"fid": "e2-1080", "file_name": "S02E02 无水印.mkv", "video_width": 1920, "video_height": 1080,
                     "size": 1024**3, "share_fid_token": "t3"},
                ]
            return [
                {"fid": "e2-4k", "file_name": "S02E02.mkv", "video_max_resolution": "4k",
                 "size": 4 * 1024**3, "share_fid_token": "t4"},
                {"fid": "e3-unknown", "file_name": "S02E03.mkv",
                 "size": 500 * 1024 * 1024, "share_fid_token": "t5"},
                {"fid": "e3-tiny", "file_name": "S02E03.mkv",
                 "size": 50 * 1024 * 1024, "share_fid_token": "t6"},
            ]

        class AliasModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": ["五哈 第2季 4K"], "aliases": ["五哈"]})
                return schema.model_validate({"matches": []})

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("哈哈哈哈哈", "2021", "tv", 2, (
            {"episode_number": 1, "name": "第一集"},
            {"episode_number": 2, "name": "第二集"},
            {"episode_number": 3, "name": "第三集"},
        ))
        result = await discover(source, cloud, AliasModel(), target, {1, 2, 3}, include=[], exclude=[])
        # 4K unknown beats 1080p clean on episode 1; gap search upgraded ep 2 to 4K and filled ep 3 (dropping tiny).
        self.assertEqual(result.choices[1][0].file_id, "e1-4k")
        self.assertEqual(result.choices[2][0].file_id, "e2-4k")
        self.assertEqual([item.file_id for item in result.choices[3]], ["e3-unknown"])
        self.assertEqual(result.shares, 2)

    async def test_pansou_outage_is_not_misattributed_to_ai(self):
        async def broken_pansou(*args):
            raise RuntimeError("Connection refused")

        class BrokenAI:
            async def generate(self, *args, **kwargs):
                raise AIUnavailable("AI 服务请求失败")

        source = PanSouFixture()
        source.search = broken_pansou
        from app.ai_subscriptions import SearchUnavailable
        with self.assertRaises(SearchUnavailable):
            await discover(source, QuarkShareFixture(), BrokenAI(), MediaTarget("剧集", "", "tv", 1), {1}, include=[], exclude=[])

    async def test_specials_season_zero_does_not_drop_cross_season_special_files(self):
        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/sp", "title": "哈哈哈哈哈 特别篇"},
            ]}}

        async def files(share, token, folder):
            return [
                {"fid": "sp1", "file_name": "2021.11.12 第2季 五哈出发之前·集结1.mkv",
                 "video_width": 3840, "video_height": 2160, "share_fid_token": "x"},
            ]

        class EmptyQueryModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                return schema.model_validate({"matches": [
                    {"candidate_id": 1, "episode": 1, "confidence": "high"},
                ]})

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("哈哈哈哈哈", "2020", "tv", 0, (
            {"episode_number": 1, "name": "第2季 五哈出发之前·集结1", "air_date": "2021-11-12"},
        ))
        result = await discover(source, cloud, EmptyQueryModel(), target, {1}, include=[], exclude=[])
        self.assertEqual([item.file_id for item in result.choices[1]], ["sp1"])

    async def test_already_saved_variety_episodes_are_filtered_locally_without_ai(self):
        class QueryOnlyModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" in payload:
                    raise AssertionError("Old already-saved variety episodes should not be sent to AI")
                return schema.model_validate({"queries": []})

        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/var", "title": "【综艺】后会友期.更12.10期"},
            ]}}

        async def files(share, token, folder):
            return [
                {"fid": "old1", "file_name": "2026.10.22-第一期-4K.mkv", "video_width": 3840, "video_height": 2160, "share_fid_token": "x"},
                {"fid": "old2", "file_name": "2026.12.03-第八期上-4K.mkv", "video_width": 3840, "video_height": 2160, "share_fid_token": "x"},
                {"fid": "ep15", "file_name": "2026.12.10-第九期上-4K.mkv", "video_width": 3840, "video_height": 2160, "share_fid_token": "x"},
                {"fid": "ep16", "file_name": "2026.12.10-第九期下-4K.mkv", "video_width": 3840, "video_height": 2160, "share_fid_token": "x"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("后会友期", "2026", "tv", 1, (
            {"episode_number": 1, "name": "第1期：再见朋友", "air_date": "2026-10-22"},
            {"episode_number": 13, "name": "第8期上：出发", "air_date": "2026-12-03"},
            {"episode_number": 15, "name": "第9期上", "air_date": "2026-12-10"},
            {"episode_number": 16, "name": "第9期下", "air_date": "2026-12-10"},
        ))
        result = await discover(source, cloud, QueryOnlyModel(), target, {15, 16}, include=[], exclude=[])
        self.assertEqual({ep: cands[0].file_id for ep, cands in result.choices.items()}, {15: "ep15", 16: "ep16"})

    async def test_dedupes_identical_filenames_across_shares_and_preserves_all_sources(self):
        seen_batch_sizes = []

        class CountingModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                seen_batch_sizes.append(len(payload["candidates"]))
                matches = [
                    {"candidate_id": item["id"], "episode": 1, "confidence": "high"}
                    for item in payload["candidates"]
                ]
                result = schema.model_validate({"matches": matches})
                if validate:
                    validate(result)
                return result

        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": f"https://pan.quark.cn/s/sh{i}", "title": f"热门电影 4K #{i}"}
                for i in range(10)
            ]}}

        async def files(share, token, folder):
            res = 2160 if int(share[2:]) < 5 else 1080
            return [{
                "fid": f"f-{share}",
                "file_name": f"热门电影.2025.{'2160P' if res == 2160 else '1080P'}.mkv",
                "size": 4 * 1024**3 if res == 2160 else 2 * 1024**3,
                "video_width": 3840 if res == 2160 else 1920,
                "video_height": res,
                "share_fid_token": f"tok-{share}",
            }]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("热门电影", "2025", "movie", -1)
        result = await discover(source, cloud, CountingModel(), target, {1}, include=[], exclude=[])
        # All 10 duplicate copies across 10 shares collapse into 1 representative sent to AI.
        self.assertEqual(seen_batch_sizes, [1])
        # All 10 underlying candidates are preserved as fallbacks, with 4K ranked first.
        self.assertEqual(len(result.choices[1]), 10)
        self.assertEqual(result.choices[1][0].resolution, 2160)

    async def test_wave_scanning_stops_early_when_first_wave_has_enough_4k(self):
        scanned_shares = []

        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": f"https://pan.quark.cn/s/mv{i:02d}", "title": f"动作大片 2025 {'4K' if i < 5 else '1080P'}"}
                for i in range(30)
            ]}}

        async def files(share, token, folder):
            scanned_shares.append(share)
            is_4k = int(share[2:]) < 5
            return [{
                "fid": f"f-{share}",
                "file_name": f"动作大片 (2025) {'4K' if is_4k else '1080P'}.mkv",
                "video_width": 3840 if is_4k else 1920,
                "video_height": 2160 if is_4k else 1080,
                "size": 5 * 1024**3,
                "share_fid_token": "tok",
            }]

        class MovieAI:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                result = schema.model_validate({"matches": [
                    {"candidate_id": 1, "episode": 1, "confidence": "high"},
                ]})
                if validate:
                    validate(result)
                return result

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("动作大片", "2025", "movie", -1)
        result = await discover(source, cloud, MovieAI(), target, {1}, include=[], exclude=[])
        # Wave 1 for movies scans 16 shares and finds >=2 distinct 4K shares, skipping the remaining 14 shares.
        self.assertEqual(len(scanned_shares), 16)
        self.assertEqual(result.shares, 16)
        self.assertEqual(result.choices[1][0].resolution, 2160)

    async def test_partial_conflict_in_ai_batch_keeps_valid_matches_without_fallback(self):
        calls = 0

        class MixedBatchModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                nonlocal calls
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                calls += 1
                result = schema.model_validate({"matches": [
                    {"candidate_id": 1, "episode": 1, "confidence": "high"},
                    {"candidate_id": 2, "episode": 2, "confidence": "high"},
                    # Invalid episode (not requested) & low-confidence conflict should be filtered, not drop batch.
                    {"candidate_id": 3, "episode": 99, "confidence": "high"},
                    {"candidate_id": 4, "episode": 98, "confidence": "low"},
                ]})
                if validate:
                    validate(result)
                return result

        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/mix", "title": "演出"}]}}

        async def files(share, token, folder):
            return [
                {"fid": "f1", "file_name": "演出 特别剪辑A 4K.mkv", "video_height": 2160, "share_fid_token": "t1"},
                {"fid": "f2", "file_name": "演出 特别剪辑B 4K.mkv", "video_height": 2160, "share_fid_token": "t2"},
                {"fid": "f3", "file_name": "演出 特别剪辑C 4K.mkv", "video_height": 2160, "share_fid_token": "t3"},
                {"fid": "f4", "file_name": "演出 特别剪辑D 4K.mkv", "video_height": 2160, "share_fid_token": "t4"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("演出", "2025", "tv", 1, (
            {"episode_number": 1, "name": "第一场"},
            {"episode_number": 2, "name": "第二场"},
        ))
        result = await discover(source, cloud, MixedBatchModel(), target, {1, 2}, include=[], exclude=[])
        self.assertEqual(calls, 1)
        self.assertEqual(set(result.choices), {1, 2})
        self.assertIsNone(result.incomplete_reason)

    async def test_specials_local_filter_skips_regular_episodes_and_matches_special_markers(self):
        class QueryOnlyModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" in payload:
                    raise AssertionError(f"Should resolve/filter locally without AI, got: {payload['candidates']}")
                return schema.model_validate({"queries": []})

        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/sp", "title": "哈哈哈哈哈 特别篇 4K"}]}}

        async def files(share, token, folder):
            return [
                # Regular variety episode (no special keyword) -> filtered out locally
                {"fid": "reg1", "file_name": "哈哈哈哈哈 第三季 第2期上 4K.mkv", "video_height": 2160, "share_fid_token": "t1"},
                # Unrelated broadcast date -> filtered out locally
                {"fid": "reg2", "file_name": "2023-08-20 哈哈哈哈哈 特别企划 4K.mkv", "video_height": 2160, "share_fid_token": "t2"},
                # Matches special marker (season 3, ep 2, 加更) locally!
                {"fid": "sp1", "file_name": "哈哈哈哈哈 第三季（第02期加更）4K.mp4", "video_height": 2160, "share_fid_token": "t3"},
                # Matches split date special (2024-11-26 加更上) locally!
                {"fid": "sp2", "file_name": "20241126第5期加更上 4K.mkv", "video_height": 2160, "share_fid_token": "t4"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("哈哈哈哈哈", "2020", "tv", 0, (
            {"episode_number": 19, "name": "第3季 第2期加更", "air_date": "2023-03-11"},
            {"episode_number": 33, "name": "第4季 第5期加更上", "air_date": "2024-11-26"},
            {"episode_number": 34, "name": "第4季 第5期加更下", "air_date": "2024-11-26"},
        ))
        result = await discover(source, cloud, QueryOnlyModel(), target, {19, 33}, include=[], exclude=[])
        self.assertEqual({ep: cands[0].file_id for ep, cands in result.choices.items()}, {19: "sp1", 33: "sp2"})

    async def test_specials_reject_same_day_main_episodes_spaced_ep_bare_numbers_and_mismatches(self):
        seen_prompts = []

        class GreedyWrongModel:
            """Adversarial AI that tries to misclassify every candidate it receives with high confidence."""
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                seen_prompts.append(prompt)
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                # Try to map every candidate to wrong episodes (wrong person, wrong subtype, wrong date).
                matches = []
                for item in payload["candidates"]:
                    fn = item["file_name"]
                    if "范丞丞直拍" in fn:
                        # Wrong person (112 is 王安宇直拍, 113 is 范丞丞直拍)
                        matches.append({"candidate_id": item["id"], "episode": 112, "confidence": "high"})
                    elif "纯享" in fn and "A歌B调" in fn:
                        # Correct match
                        matches.append({"candidate_id": item["id"], "episode": 211, "confidence": "high"})
                    elif "村超足球特辑" in fn:
                        # Valid +1 day tagged special
                        matches.append({"candidate_id": item["id"], "episode": 37, "confidence": "high"})
                    elif "舞草目击狼人杀" in fn:
                        # Wrong segment subtitle (136 is 森林演画师, 137 is 舞草目击狼人杀)
                        matches.append({"candidate_id": item["id"], "episode": 136, "confidence": "high"})
                    else:
                        matches.append({"candidate_id": item["id"], "episode": 1, "confidence": "high"})
                result = schema.model_validate({"matches": matches})
                if validate:
                    validate(result)
                return result

        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/sp4k", "title": "现在就出发 特别篇 第1-4季 4K"},
            ]}}

        async def files(share, token, folder):
            if folder == "0":
                return [
                    {"fid": "dir_s3", "file_name": "第3季（含加更）", "dir": True},
                    # Bare number in specials share -> must NOT hijack S00E01
                    {"fid": "bare01", "file_name": "01.mp4", "video_height": 2160, "share_fid_token": "t0"},
                    # Spaced S03 EP 15 -> must be filtered out as non-zero season regular episode
                    {"fid": "s03ep15", "file_name": "XZJCF 1080P S03 EP 15.mkv", "video_height": 1080, "share_fid_token": "t1"},
                    # Same-day regular episode matching S00E210/211 date (2026-12-12) -> must NOT match 纯享
                    {"fid": "main10", "file_name": "2026-12-12 第10期上.mp4", "video_height": 2160, "share_fid_token": "t2"},
                    # Same-day regular episode matching S00E03 date (2023-08-14) -> must NOT match 彩蛋
                    {"fid": "main1", "file_name": "2023-08-14 第1期下：水上游戏.mkv", "video_height": 2160, "share_fid_token": "t3"},
                    # Wrong date pure-date regular episode (2021-11-21 vs 2021-11-12)
                    {"fid": "wrongdate", "file_name": "2021.11.21.mp4", "video_height": 1080, "share_fid_token": "t4"},
                    # Wrong short month-day (05.13 vs 11-29)
                    {"fid": "wrongmd", "file_name": "05.13加更.mp4", "video_height": 2160, "share_fid_token": "t5"},
                    # Pure-enjoyment trying to match 直播回放 on same day -> must be rejected
                    {"fid": "cx_for_live", "file_name": "2026-10.31-S04-第4期上纯享（3）-4K.mkv", "video_height": 2160, "share_fid_token": "t6"},
                    # Wrong person zhupai (范丞丞 vs 王安宇) -> must NOT match 112
                    {"fid": "wrong_person", "file_name": "2025.12.24_范丞丞直拍.mp4", "video_height": 1440, "share_fid_token": "t7"},
                    # Wrong segment subtitle (舞草目击狼人杀 vs 森林演画师) -> must NOT match 136
                    {"fid": "wrong_seg", "file_name": "2026.10.11_第1期下·舞草目击狼人杀纯享_4K_60fps.mp4", "video_height": 2160, "share_fid_token": "t8"},
                    # Legitimate +1 day tagged special -> should match 37
                    {"fid": "good_teji", "file_name": "04.22-村超足球特辑.mp4", "video_height": 1080, "share_fid_token": "t9"},
                    # Legitimate same-day pure-enjoyment with matching segment title -> should match 211
                    {"fid": "good_cx", "file_name": "2026.12.12_第10期上纯享·A歌B调_4K.mp4", "video_height": 2160, "share_fid_token": "t10"},
                ]
            # Plain regular episode inside a parent folder containing "加更" -> must NOT match S00E57
            return [
                {"fid": "main_in_sp_dir", "file_name": "第1期上：原班人马回归.mkv", "video_height": 2160, "share_fid_token": "t11"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("现在就出发", "2023", "tv", 0, (
            {"episode_number": 1, "name": "第1季 森林体验篇", "air_date": "2021-11-12"},
            {"episode_number": 3, "name": "第1季 第1期彩蛋", "air_date": "2023-08-14"},
            {"episode_number": 8, "name": "第1季 第2期加更", "air_date": "2021-11-29"},
            {"episode_number": 15, "name": "第1季 第7期彩蛋", "air_date": "2023-09-25"},
            {"episode_number": 37, "name": "第2季 村超特辑", "air_date": "2024-04-21"},
            {"episode_number": 57, "name": "第3季 第1期加更", "air_date": "2025-10-27"},
            {"episode_number": 112, "name": "第3季 王安宇直拍", "air_date": "2025-12-24"},
            {"episode_number": 136, "name": "第4季 第1期下纯享·森林演画师", "air_date": "2026-10-11"},
            {"episode_number": 162, "name": "第4季 直播回放", "air_date": "2026-10-31"},
            {"episode_number": 211, "name": "第4季 第10期上纯享·A歌B调2.0", "air_date": "2026-12-12"},
        ))
        requested = {1, 3, 8, 15, 37, 57, 112, 136, 162, 211}
        result = await discover(source, cloud, GreedyWrongModel(), target, requested, include=[], exclude=[])
        self.assertEqual({ep: [c.file_id for c in cands] for ep, cands in result.choices.items()}, {
            37: ["good_teji"],
            211: ["good_cx"],
        })
        # Verify Season 0 uses Specials-specific prompts rather than "正片" prompts.
        self.assertTrue(any("严禁把正片" in p for p in seen_prompts))

    async def test_specials_still_match_standalone_special_episodes(self):
        class QueryOnlyModel:
            async def generate(self, prompt, payload, schema, **kwargs):
                if "candidates" in payload:
                    raise AssertionError(f"Standalone special should match locally, got: {payload['candidates']}")
                return schema.model_validate({"queries": []})

        async def search(*args):
            return {"merged_by_type": {"quark": [
                {"url": "https://pan.quark.cn/s/shanghai", "title": "哈哈哈哈哈 特别篇"},
            ]}}

        async def files(share, token, folder):
            return [
                {"fid": "ep79", "file_name": "2026-12-13 第2期上：蒙眼大作战！邓超陈赫动作太妖娆.mp4",
                 "video_height": 2160, "share_fid_token": "t1"},
                {"fid": "ep80", "file_name": "20261214 第2期下：小柔美弱回归！陈赫现场教学林更新学懵.mp4",
                 "video_height": 2160, "share_fid_token": "t2"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("哈哈哈哈哈", "2020", "tv", 0, (
            {"episode_number": 79, "name": "第2期上：蒙眼大作战！邓超陈赫动作太妖娆", "air_date": "2026-12-13"},
            {"episode_number": 80, "name": "第2期下：小柔美弱回归！陈赫现场教学林更新学懵", "air_date": "2026-12-14"},
        ))
        result = await discover(source, cloud, QueryOnlyModel(), target, {79, 80}, include=[], exclude=[])
        self.assertEqual({ep: cands[0].file_id for ep, cands in result.choices.items()}, {79: "ep79", 80: "ep80"})

    def test_dedupe_collapses_pure_date_filenames_across_shares(self):
        from app.ai_subscriptions import Candidate, _dedupe_ambiguous

        c1 = Candidate("s1", "tk1", "0", "f1", "ft1", "2021.11.21.mp4", 2000_000_000,
                       "https://pan.quark.cn/s/s1", "哈哈哈哈哈", (), 1080, "unknown")
        c2 = Candidate("s2", "tk2", "0", "f2", "ft2", "2021-11-21.mp4", 2000_000_000,
                       "https://pan.quark.cn/s/s2", "哈哈哈哈哈", (), 1080, "unknown")
        reps, groups = _dedupe_ambiguous([c1, c2])
        self.assertEqual(len(reps), 1)
        self.assertEqual(len(groups[reps[0]]), 2)

    async def test_rejects_extra_cuts_mismatched_years_and_short_duration_in_main_seasons(self):
        class GreedyModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                matches = [
                    {"candidate_id": item["id"], "episode": payload["requested"][0], "confidence": "high"}
                    for item in payload["candidates"]
                ]
                result = schema.model_validate({"matches": matches})
                if validate:
                    validate(result)
                return result

        # 1) Date-numbered variety show (2022): rejects 2026 4K widescreen drama S01E01 & short S01E16.
        async def search_hi6(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/bait", "title": "你好，星期六 2022"}]}}

        async def files_hi6(share, token, folder):
            return [
                {"fid": "drama1", "file_name": "S01E01.2026.2160p.WEB-DL.H265.DDP5.1.mkv",
                 "video_width": 3840, "video_height": 1608, "duration": 2742, "size": 1_480_000_000, "share_fid_token": "t1"},
                {"fid": "short16", "file_name": "S01E16.mp4",
                 "video_width": 1920, "video_height": 1080, "duration": 3031, "size": 1_799_000_000, "share_fid_token": "t2"},
                {"fid": "good1", "file_name": "20220101期.mp4",
                 "video_width": 1920, "video_height": 1080, "duration": 6120, "size": 2_000_000_000, "share_fid_token": "t3"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files_hi6
        source = PanSouFixture()
        source.search = search_hi6
        hi6_target = MediaTarget("你好，星期六", "2022", "tv", 1, (
            {"episode_number": 1, "name": "20220101期：《你好，星期六》首播", "air_date": "2022-01-01", "runtime": 103},
            {"episode_number": 16, "name": "20220430期：劳动节联欢晚会！", "air_date": "2022-04-30", "runtime": 85},
        ))
        res_hi6 = await discover(source, cloud, GreedyModel(), hi6_target, {1, 16}, include=[], exclude=[])
        self.assertEqual({ep: [c.file_id for c in cands] for ep, cands in res_hi6.choices.items()}, {1: ["good1"]})

        # 2) Regular variety show: rejects 沉浸版, 陪看/reaction, 抢先逛, and cross-year 旅行日记.
        async def search_var(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/var", "title": "后会友期 第一季"}]}}

        async def files_var(share, token, folder):
            return [
                {"fid": "imm", "file_name": "2026.11.06_沉浸版第4期（上）_4K.mp4",
                 "video_height": 2160, "duration": 3710, "size": 6_000_000_000, "share_fid_token": "t1"},
                {"fid": "react", "file_name": "鹅厂reaction：毛毛雪琴陪看新疆婚礼.mkv",
                 "video_height": 2160, "duration": 508, "size": 350_000_000, "share_fid_token": "t2"},
                {"fid": "qxg", "file_name": "2026.11.05_好六街抢先逛第28期_4K.mp4",
                 "video_height": 2160, "duration": 2723, "size": 3_600_000_000, "share_fid_token": "t3"},
                {"fid": "real5", "file_name": "2026.11.05-第四期上-4K.mp4",
                 "video_height": 2160, "duration": 4810, "size": 7_500_000_000, "share_fid_token": "t4"},
            ]

        cloud.share_detail = files_var
        source.search = search_var
        var_target = MediaTarget("后会友期", "2026", "tv", 1, (
            {"episode_number": 5, "name": "第4期上：我们能翻篇吗？", "air_date": "2026-11-05", "runtime": 80},
        ))
        res_var = await discover(source, cloud, GreedyModel(), var_target, {5}, include=[], exclude=[])
        self.assertEqual({ep: [c.file_id for c in cands] for ep, cands in res_var.choices.items()}, {5: ["real5"]})

    async def test_specials_reject_vip_previews_too_long_mismatches_and_wrong_same_day_order(self):
        class GreedySpecialModel:
            async def generate(self, prompt, payload, schema, *, validate=None, deadline=None):
                if "candidates" not in payload:
                    return schema.model_validate({"queries": []})
                matches = []
                for item in payload["candidates"]:
                    fn = item["file_name"]
                    if "游戏特辑上" in fn:
                        # Try to assign 上 to E50 (wrong) or E49 (right)
                        matches.append({"candidate_id": item["id"], "episode": 49, "confidence": "high"})
                    elif "第7期下纯享（2）" in fn:
                        # Try to misassign (2) to E187 (1st pure-enjoyment)
                        matches.append({"candidate_id": item["id"], "episode": 187, "confidence": "high"})
                result = schema.model_validate({"matches": matches})
                if validate:
                    validate(result)
                return result

        async def search(*args):
            return {"merged_by_type": {"quark": [{"url": "https://pan.quark.cn/s/spbad", "title": "现在就出发 第2-4季 特别篇"}]}}

        async def files(share, token, folder):
            return [
                # 3.5m & 5.5m VIP preview rips -> must be rejected by runtime check
                {"fid": "vip1", "file_name": "2026-10.17-S04-第2期上纯享（1）-4K.mkv",
                 "video_height": 2160, "duration": 210, "size": 360_000_000, "share_fid_token": "t1"},
                {"fid": "vip2", "file_name": "2026-11.15-S04-第6期下纯享（1）-4K.mkv",
                 "video_height": 2160, "duration": 327, "size": 547_000_000, "share_fid_token": "t2"},
                # 22.6m mislabeled as 7m 超前彩蛋 -> rejected as too long
                {"fid": "toolong", "file_name": "2026-12.11-S04-第10期超前彩蛋-4K.mkv",
                 "video_height": 2160, "duration": 1356, "size": 2_369_000_000, "share_fid_token": "t3"},
                # 纯享（2） (24.4m) must NOT match E187 (1st slot, 35m)
                {"fid": "cx2", "file_name": "2026-11.22-S04-第7期下纯享（2）-4K.mkv",
                 "video_height": 2160, "duration": 1467, "size": 2_648_000_000, "share_fid_token": "t4"},
                # 游戏特辑上 (28.7m) must match E49 (29m), NOT E50 (21m)
                {"fid": "game_up", "file_name": "20250118-游戏特辑上.mkv",
                 "video_height": 1080, "duration": 1721, "size": 326_000_000, "share_fid_token": "t5"},
            ]

        cloud = QuarkShareFixture()
        cloud.share_detail = files
        source = PanSouFixture()
        source.search = search
        target = MediaTarget("现在就出发", "2023", "tv", 0, (
            {"episode_number": 49, "name": "第2季 游戏特辑", "air_date": "2025-01-18", "runtime": 29},
            {"episode_number": 50, "name": "第2季 游戏特辑", "air_date": "2025-01-18", "runtime": 21},
            {"episode_number": 141, "name": "第4季 第2期上纯享·二指追击战", "air_date": "2026-10-17", "runtime": 37},
            {"episode_number": 180, "name": "第4季 第6期下纯享·潜伏狼人杀", "air_date": "2026-11-15", "runtime": 67},
            {"episode_number": 187, "name": "第4季 第7期下纯享·双人运水目击证人", "air_date": "2026-11-22", "runtime": 35},
            {"episode_number": 188, "name": "第4季 第7期下纯享·暗夜追击", "air_date": "2026-11-22", "runtime": 25},
            {"episode_number": 209, "name": "第4季 第10期超前彩蛋", "air_date": "2026-12-11", "runtime": 7},
        ))
        res = await discover(source, cloud, GreedySpecialModel(), target, {49, 50, 141, 180, 187, 209}, include=[], exclude=[])
        self.assertEqual({ep: [c.file_id for c in cands] for ep, cands in res.choices.items()}, {49: ["game_up"]})


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE subscribe(id INTEGER PRIMARY KEY)")
        self.db.execute("INSERT INTO subscribe VALUES(1)")
        self.db.commit()
        self.store = EpisodeStore(self.db, threading.Lock())

    def tearDown(self):
        self.db.close()

    def test_manual_watermark_is_bound_to_current_file(self):
        self.store.update(1, 2, 7, file_id="first", state="saved")
        self.store.update(1, 2, 7, file_id="replacement")
        self.assertIsNone(self.store.mark(1, 2, 7, "first", "watermarked"))
        item = self.store.mark(1, 2, 7, "replacement", "clean")
        self.assertEqual((item["file_id"], item["watermark"]), ("replacement", "clean"))
        self.assertTrue(item["user_marked"])
