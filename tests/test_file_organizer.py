import asyncio
import importlib
import json
import sqlite3
import unittest
import tempfile
from pathlib import Path
from posixpath import basename, dirname, join
from unittest.mock import patch

import httpx
from fastapi import HTTPException


original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class TestDrive:
    def __init__(self, *files):
        self.files = set(files)
        self.directories = set()
        self.move_error = False
        for file in files:
            parent = dirname(file)
            while parent != "/":
                self.directories.add(parent)
                parent = dirname(parent)

    async def ls(self, path, *, per_page=1000):
        if path not in self.directories:
            raise HTTPException(502, "Directory not found")
        return [
            {"name": basename(entry), "is_dir": entry in self.directories, "size": 128,
             "modified": "2026-06-01T00:00:00Z"}
            for entry in sorted(self.files | self.directories) if dirname(entry) == path
        ][:per_page or None]

    def _norm(self, path):
        return path

    async def quark_mount(self, scope):
        return None

    async def mkdir(self, path):
        if dirname(path) not in self.directories or path in self.files:
            raise HTTPException(502, "Cannot create directory")
        self.directories.add(path)

    async def rename(self, path, name):
        self.change_path(path, join(dirname(path), name))

    async def move(self, source, target, names):
        if self.move_error:
            raise HTTPException(502, "Move refused")
        for name in names:
            self.change_path(join(source, name), join(target, name))

    def change_path(self, source, target):
        if source not in self.files or target in self.files | self.directories:
            raise HTTPException(502, "File missing or target exists")
        self.files.remove(source)
        self.files.add(target)


class NativeQuarkFixture:
    mount = "/Quake"
    path = mount + "/影视/电影"
    original = path + "/测试电影 (2024) 4K.mkv"
    destination = path + "/测试电影 (2024)/测试电影 (2024).mkv"

    def __init__(self):
        self.entries = {
            "subfolder-root": (self.mount, True),
            "library": (self.mount + "/影视", True),
            "movies": (self.path, True),
            "video": (self.original, False),
        }
        self.writes = []
        self.pending_move = []
        self.leave_in_source = set()

    def response(self, request):
        url = request.url.path
        if request.url.host == "storage.test":
            if url == "/api/auth/login":
                data = {"token": "mock-openlist-token"}
            elif url == "/api/admin/storage/list":
                data = {"total": 1, "content": [{
                    "id": 10, "driver": "Quark", "mount_path": self.mount,
                    "addition": json.dumps({"root_folder_id": "subfolder-root", "cookie": "mounted-cookie=test"}),
                }]}
            elif url == "/api/fs/list":
                path = json.loads(request.content)["path"]
                data = {"content": [{"name": basename(name), "is_dir": is_dir, "size": 128}
                                    for name, is_dir in self.entries.values() if dirname(name) == path]}
            else:
                raise AssertionError(f"Unexpected OpenList request {url}")
            return httpx.Response(200, json={"code": 200, "data": data})
        if request.headers.get("Cookie") != "mounted-cookie=test":
            raise AssertionError("Expected the selected mount's credentials")
        if url.endswith("/file/sort"):
            folder, _ = self.entries[request.url.params["pdir_fid"]]
            data = {"list": [{"fid": fid, "file_name": basename(name), "dir": is_dir, "size": 128,
                              "created_at": 1710000000000, "updated_at": 1710000000000}
                             for fid, (name, is_dir) in self.entries.items() if dirname(name) == folder]}
        elif url.endswith("/task"):
            for fid, target in self.pending_move:
                if fid not in self.leave_in_source:
                    self.entries[fid] = (target, False)
            data = {"status": 2}
        else:
            body = json.loads(request.content)
            self.writes.append(url.rsplit("/", 1)[-1])
            if url.endswith("/file"):
                self.entries["new-folder"] = (join(self.entries[body["pdir_fid"]][0], body["file_name"]), True)
                data = {"fid": "new-folder"}
            elif url.endswith("/rename"):
                file, _ = self.entries[body["fid"]]
                self.entries[body["fid"]] = (join(dirname(file), body["file_name"]), False)
                data = {}
            elif url.endswith("/delete"):
                for fid in body["filelist"]:
                    folder, is_dir = self.entries[fid]
                    if is_dir:
                        assert not any(dirname(p) == folder for p, _ in self.entries.values())
                    del self.entries[fid]
                data = {}
            elif url.endswith("/move"):
                folder = self.entries[body["to_pdir_fid"]][0]
                self.pending_move = [(fid, join(folder, basename(self.entries[fid][0]))) for fid in body["filelist"]]
                data = {"task_id": "quark-move"}
            else:
                raise AssertionError(f"Unexpected Quark request {url}")
        return httpx.Response(200, json={"status": 200, "code": 0, "data": data})


class FileOrganizerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(main.core, "DATA", Path(self.enterContext(tempfile.TemporaryDirectory()))))
        self.enterContext(patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request", side_effect=self.provider_response,
        ))
        self.enterContext(patch.object(main.app.state, "file_organize_runs", {}, create=True))
        self.model_results = {}
        self.model_batches = []
        self.allow_model = True
        self.native_drive = None
        self.episode_rows = {
            1: [{"episode_number": 1, "name": "初次见面", "air_date": "2024-01-01"}],
            2: [{"episode_number": 2, "name": "第二期上", "air_date": "2025-01-02"},
                {"episode_number": 3, "name": "第二期下", "air_date": "2025-01-02"}],
        }
        mock_settings = {
            "library_root": "/Quake/影视",
            "openlist_url": "https://storage.test",
            "tmdb_api_key": "fake-tmdb-key",
            "secret": "file-organizer-test-signing-key",
            "ai_subscription_config": {
                "profiles": [{
                    "id": "test", "name": "Test", "provider": "custom", "protocol": "openai_chat",
                    "base_url": "https://model.test/v1", "model": "fixture", "api_key": "fake-model-key",
                }],
                "primary_id": "test",
                "fallback_ids": [],
            },
        }
        original_settings = main.core.get_setting
        self.enterContext(patch.object(
            main.core, "get_setting",
            side_effect=lambda name: mock_settings[name] if name in mock_settings else original_settings(name),
        ))
        self.auth = {"Authorization": f"Bearer {main.issue_token('admin')}"}
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test/api/v1/")
        self.addAsyncCleanup(self.client.aclose)

    def provider_response(self, request):
        if self.native_drive and request.url.host in {"storage.test", "drive-pc.quark.cn"}:
            return self.native_drive.response(request)
        if request.url.host == "model.test":
            self.assertEqual(request.url.path, "/v1/chat/completions")
            if not self.allow_model:
                return httpx.Response(503, json={})
            payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
            self.model_batches.append([file["path"] for file in payload["files"]])
            matches = []
            for file in payload["files"]:
                if match := self.model_results.get(basename(file["path"])):
                    title, kind, *_ = match
                    matches.append({"ids": [file["id"]], "title": title, "kind": kind})
            return httpx.Response(200, json={"choices": [
                {"message": {"content": json.dumps({"works": matches}, ensure_ascii=False)}},
            ]})
        self.assertEqual(request.url.host, "api.themoviedb.org")
        if request.url.path == "/3/search/multi":
            items = {
                "测试剧集": {"id": 100, "name": "测试剧集", "first_air_date": "2024-01-01", "media_type": "tv"},
                "测试电影": {"id": 101, "title": "测试电影", "release_date": "2024-02-01", "media_type": "movie"},
            }
            item = items.get(request.url.params["query"])
            return httpx.Response(200, json={"results": [item] if item else []})
        if request.url.path == "/3/tv/100":
            return httpx.Response(200, json={"id": 100, "name": "测试剧集", "first_air_date": "2024-01-01",
                                             "seasons": [{"season_number": season} for season in self.episode_rows]})
        if request.url.path in ("/3/tv/100/season/1", "/3/tv/100/season/2"):
            season = int(request.url.path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"episodes": self.episode_rows[season]})
        raise AssertionError(f"Unexpected request path {request.url.path}")

    async def get_run(self, run_id):
        result = await self.client.get(f"files/organize/{run_id}", headers=self.auth)
        self.assertEqual(result.status_code, 200)
        return result.json()

    async def preview(self, path):
        start = await self.client.post("files/organize", headers=self.auth, json={"path": path})
        self.assertEqual(start.status_code, 202)
        return await self.get_run(start.json()["id"])

    async def confirm(self, run_id):
        response = await self.client.post(f"files/organize/{run_id}/apply", headers=self.auth)
        self.assertEqual(response.status_code, 202)
        return await self.get_run(run_id)

    async def organize(self, path, drive):
        with patch.object(main, "OL", drive):
            plan = await self.preview(path)
            if plan["status"] == "ready":
                return await self.confirm(plan["id"])
        return plan

    async def test_previews_paths_without_writing_then_merges_seasons_on_confirmation(self):
        library = "/Quake/影视"
        tv = library + "/电视剧"
        s01 = tv + "/测试剧集S01/1080p/正片/月度打包/"
        s02 = tv + "/测试剧集 第二季/"
        first = s01 + "E01.mp4"
        subtitle = s01 + "E01.zh-Hans.srt"
        second = s02 + "2025.01.02 第2期下.mp4"
        existing = tv + "/测试剧集 (2024)/Season 02/测试剧集 (2024) - S02E02.mp4"
        movie = library + "/待整理/测试电影 (2024) 4K.mkv"
        private_file = s02 + "个人文件.txt"
        drive = TestDrive(first, subtitle, second, movie, existing, private_file)
        self.model_results = {
            basename(first): ("测试剧集", "tv", 1, 1),
            basename(second): ("测试剧集", "tv", 2, 3),
            basename(movie): ("测试电影", "movie", None, None),
        }

        destinations = {
            first: tv + "/测试剧集 (2024)/Season 01/测试剧集 (2024) - S01E01.mp4",
            subtitle: tv + "/测试剧集 (2024)/Season 01/测试剧集 (2024) - S01E01.zh-Hans.srt",
            second: tv + "/测试剧集 (2024)/Season 02/测试剧集 (2024) - S02E03.mp4",
            movie: library + "/电影/测试电影 (2024)/测试电影 (2024).mkv",
        }
        before = (drive.files.copy(), drive.directories.copy())
        with patch.object(main, "OL", drive):
            plan = await self.preview(library)
            self.assertEqual(plan["status"], "ready")
            self.assertEqual(plan["items"], [])
            self.assertEqual((drive.files, drive.directories), before)
            changes = [item for item in plan["plan"] if item["action"] == "change"]
            self.assertEqual({item["original_path"]: item["new_path"] for item in changes}, destinations)
            self.assertEqual({item["original_name"]: item["new_name"] for item in changes}, {
                basename(source): basename(target) for source, target in destinations.items()
            })
            result = await self.confirm(plan["id"])
            self.assertEqual(await self.confirm(plan["id"]), result)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["failed"], 0)
        self.assertEqual({item["original_path"]: item["new_path"] for item in result["items"]}, destinations)
        self.assertIn(existing, drive.files)
        self.assertIn(private_file, drive.files)
        self.assertTrue(all(item["new_path"] in drive.files for item in result["items"]))
        again = await self.organize(library, drive)
        self.assertEqual(again["items"], [])

    async def test_quark_mount_previews_and_applies_through_native_file_ids(self):
        from app.clients import OpenList

        self.native_drive = drive = NativeQuarkFixture()
        self.model_results = {basename(drive.original): ("测试电影", "movie", None, None)}
        with patch.object(main, "OL", OpenList()):
            plan = await self.preview(drive.path)
            self.assertEqual(plan["backend"], "quark")
            self.assertEqual(plan["plan"][0]["original_path"], drive.original)
            self.assertEqual(plan["plan"][0]["new_path"], drive.destination)
            self.assertEqual(drive.writes, [])
            result = await self.confirm(plan["id"])

        self.assertEqual(drive.writes, ["file", "rename", "move"])
        self.assertEqual(drive.entries["video"][0], drive.destination)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["items"][0]["new_path"], drive.destination)

    async def test_native_batch_checks_each_id_and_reports_partial_moves(self):
        from app.clients import OpenList

        self.native_drive = drive = NativeQuarkFixture()
        del drive.entries["video"]
        dst = drive.path + "/测试剧集 (2024)/Season 01"
        drive.entries["show"] = (dirname(dst), True)
        drive.entries["season"] = (dst, True)
        for i in range(1, 5):
            drive.entries[str(i)] = (f"{drive.path}/测试剧集.S01E{i:02}.mp4", False)
            self.episode_rows[1].append({"episode_number": i, "name": f"第{i}集"})
        with patch.object(main, "OL", OpenList()):
            plan = await self.preview(drive.path)
            self.assertEqual(len(plan["plan"]), 4)
            drive.entries["replacement"] = drive.entries.pop("4")
            drive.leave_in_source.add("3")
            result = await self.confirm(plan["id"])
        self.assertEqual(drive.writes, ["rename", "rename", "rename", "move"])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual({r["new_path"] for r in result["items"]}, {drive.entries[str(i)][0] for i in (1, 2, 3)})
        self.assertEqual(dirname(drive.entries["3"][0]), drive.path)
        self.assertEqual(dirname(drive.entries["1"][0]), dst)

    async def test_archived_cleanup_checks_folder_id_and_new_contents(self):
        from app.clients import OpenList
        from app.file_organizer import OrganizeRun, _record, _quark_storage
        from pathlib import PurePosixPath as P
        self.native_drive = drive = NativeQuarkFixture()
        scope = P(drive.path)
        parent = scope / '旧目录'
        paths = [parent / name for name in ['empty', 'changed', 'refilled']]
        for path in [parent, *paths]:
            drive.entries[path.name] = (str(path), True)
        with patch.object(main, 'OL', OpenList()):
            _, binding = await _quark_storage(main.OL, scope)
            run = OrganizeRun('admin', scope, status='completed', quark_binding=binding,
                items=[_record(p / 'video.mkv', scope / 'new' / (p.name + '.mkv')) for p in paths])
            with patch.object(run, 'apply'):
                await main._apply_and_archive(run)
            uri = f'files/organize/{run.id}/empty-directories'
            preview = (await self.client.get(uri, headers=self.auth)).json()['directories']
            self.assertEqual(set(preview), {str(p) for p in [parent, *paths]})
            self.assertEqual(drive.writes, [])
            drive.entries['new-id'] = drive.entries.pop('changed')
            drive.entries['subtitle'] = (str(paths[2] / '.hidden.srt'), False)
            preview[str(scope)] = 'movies'
            result = (await self.client.post(uri, json=preview, headers=self.auth)).json()
        self.assertEqual(result['removed'], [str(paths[0])])
        self.assertEqual(set(result['retained']), {str(p) for p in [scope, parent, *paths[1:]]})
        self.assertEqual(drive.writes, ['delete'])

    async def test_large_library_previews_all_batches_and_flags_cross_batch_collisions(self):
        path = "/Quake/影视/电视剧"
        canonical = [f"{path}/长剧 (2024)/Season 01/长剧 (2024) - S01E{i:02}.mp4" for i in range(1, 4002)]
        candidates = [f"{path}/测试电影/{i:02}.mkv" for i in range(32)]
        for movie in (candidates[0], candidates[-1]):
            self.model_results[basename(movie)] = ("测试电影", "movie", None, None)
        drive = TestDrive(*canonical, *candidates)
        with patch.object(main, "OL", drive):
            plan = await self.preview(path)
        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual(len(plan["plan"]), 4003)
        self.assertEqual({row["original_path"] for row in plan["plan"] if row["action"] == "conflict"},
                         {candidates[0], candidates[-1]})
        self.assertEqual(plan["skipped"], 32)
        self.assertEqual(plan["progress"]["processed"], 32)
        self.assertEqual(plan["progress"]["videos"], 4033)
        self.assertEqual(drive.files, set(canonical + candidates))

    async def test_numbered_series_checks_catalog_once_and_only_sends_unclear_file_to_ai(self):
        path = "/Quake/影视/电视剧"
        self.episode_rows[1] = [{"episode_number": i, "name": f"第{i}集"} for i in range(1, 121)]
        files = [f"{path}/原盘/测试剧集.S01E{i:03}.mp4" for i in range(1, 121)]
        for i, name in enumerate(files, 1):
            self.model_results[basename(name)] = ("测试剧集", "tv", 1, i)
        unclear = f"{path}/电影/测试电影 (2024) 4K.mkv"
        self.model_results[basename(unclear)] = ("测试电影", "movie", None, None)
        with patch.object(main, "OL", TestDrive(*files, unclear)):
            plan = await self.preview(path)
        self.assertEqual(len(plan["plan"]), 121)
        self.assertEqual({row["new_name"] for row in plan["plan"]},
                         {f"测试剧集 (2024) - S01E{i:02}.mp4" for i in range(1, 121)} | {"测试电影 (2024).mkv"})
        self.assertEqual(self.model_batches, [["电影/" + basename(unclear)]])

    async def test_alias_group_uses_one_ai_sample_and_checks_every_episode(self):
        path = "/Quake/影视/电视剧"
        folder = path + "/测试剧集 第一季/"
        files = [folder + f"发行名.S01E{i:02}.mp4" for i in (1, 2, 3)]
        self.model_results[basename(files[0])] = ("测试剧集", "tv", 1, 1)
        self.episode_rows[1].append({"episode_number": 2, "name": "第二集"})
        with patch.object(main, "OL", TestDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual([row["original_path"] for row in plan["plan"]], files[:2])
        self.assertEqual(plan["skipped"], 1)
        self.assertEqual(sum(map(len, self.model_batches)), 1)

    async def test_episode_count_and_four_digit_episode_do_not_disambiguate_remakes(self):
        path = "/Quake/影视/电视剧"
        files = [f"{path}/全1850集/测试剧集.S01E{episode:02}.mkv" for episode in (1, 1850)]
        hits = [{"id": ident, "title": "测试剧集", "original_title": "测试剧集", "year": year, "media": "tv"}
                for ident, year in [(100, "1973"), (101, "2005")]]
        with patch.object(main.TMDB, "search_multi", return_value=hits), patch.object(main, "OL", TestDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual(plan["progress"]["ambiguous_videos"], 2)
        self.assertEqual(plan["progress"]["processed"], 2)
        self.assertEqual(plan["skipped"], 2)
        self.assertEqual(plan["error"], "")
        self.assertEqual(plan["plan"], [])
        self.assertEqual(self.model_batches, [])

    async def test_catalog_checks_broadcast_date_and_release_suffix_without_ai(self):
        path = "/Quake/影视/电视剧"
        files = [f"{path}/测试剧集 (2024)/Season 02/2025.01.02 第2期下.mp4",
                 f"{path}/原盘/测试剧集.2024.S01E01.1080p.WEB-DL.mp4"]
        with patch.object(main, "OL", TestDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual({row["new_name"] for row in plan["plan"]},
                         {"测试剧集 (2024) - S02E03.mp4", "测试剧集 (2024) - S01E01.mp4"})
        self.assertEqual(self.model_batches, [])

    async def test_scans_more_than_two_thousand_directories(self):
        path = "/Quake/影视"

        class Library(TestDrive):
            async def ls(self, directory, *, per_page=0):
                if directory == path:
                    return [{"name": str(i), "is_dir": True} for i in range(2001)]
                return []

        with patch.object(main, "OL", Library()):
            plan = await self.preview(path)
        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual(plan["progress"]["directories"], 2002)

    async def test_cancel_stops_active_read_and_releases_scan_slot(self):
        path = "/Quake/影视"
        started, stopped = asyncio.Event(), asyncio.Event()

        class WaitingDrive(TestDrive):
            async def ls(self, directory, **kw):
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.set()

        with patch.object(main, "OL", WaitingDrive()):
            request = asyncio.create_task(self.client.post("files/organize", headers=self.auth, json={"path": path}))
            try:
                await asyncio.wait_for(started.wait(), 2)
                run_id = next(iter(main.app.state.file_organize_runs))
                uri = f"files/organize/{run_id}/cancel"
                response = await self.client.post(uri, headers=self.auth)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["status"], "cancelled")
                self.assertTrue(stopped.is_set())
                self.assertEqual((await self.client.post(uri, headers=self.auth)).json()["status"], "cancelled")
                self.assertEqual((await self.client.post(f"files/organize/{run_id}/apply", headers=self.auth)).status_code, 409)
            finally:
                if not stopped.is_set():
                    request.cancel()
                await asyncio.gather(request, return_exceptions=True)
        with patch.object(main, "OL", TestDrive(path + "/说明.txt")):
            next_run = await self.preview(path)
        self.assertNotEqual(next_run["id"], run_id)
        self.assertEqual(next_run["status"], "ready")

    async def test_retries_one_disconnected_directory_and_keeps_its_siblings(self):
        path = "/Quake/影视/电影"
        files = [f"{path}/{name} (2024)/{name} (2024).mkv" for name in ("甲", "乙")]
        attempts = {}

        class FlakyDrive(TestDrive):
            async def ls(self, directory, **kw):
                attempts[directory] = attempts.get(directory, 0) + 1
                if directory == dirname(files[0]) and attempts[directory] == 1:
                    raise httpx.ConnectError("connection lost")
                return await super().ls(directory, **kw)

        with patch.object(main, "OL", FlakyDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"] for row in plan["plan"]}, set(files))
        self.assertEqual(attempts, {path: 1, dirname(files[0]): 2, dirname(files[1]): 1})

    async def test_cancellation_interrupts_ai_identification(self):
        started, stopped = asyncio.Event(), asyncio.Event()

        async def wait_for_model(*args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        path = "/Quake/影视"
        drive = TestDrive(path + "/待识别.mp4")
        with patch.object(main, "OL", drive), patch.object(main.ai.AIClient, "generate", wait_for_model):
            request = asyncio.create_task(self.client.post("files/organize", headers=self.auth, json={"path": path}))
            try:
                await asyncio.wait_for(started.wait(), 2)
                run_id = next(iter(main.app.state.file_organize_runs))
                response = await self.client.post(f"files/organize/{run_id}/cancel", headers=self.auth)
                self.assertEqual(response.json()["status"], "cancelled")
                self.assertTrue(stopped.is_set())
                self.assertEqual(drive.files, {path + "/待识别.mp4"})
            finally:
                if not stopped.is_set():
                    request.cancel()
                await asyncio.gather(request, return_exceptions=True)

    async def test_unreadable_subtree_blocks_its_targets_and_preserves_other_results(self):
        path = "/Quake/影视/电影"
        blocked = path + "/测试电影 (2024)"
        source = path + "/测试电影 (2024) 4K.mkv"
        other = path + "/另一部 (2024)/另一部 (2024).mp4"
        self.model_results[basename(source)] = ("测试电影", "movie", None, None)

        class DisconnectedDrive(TestDrive):
            async def ls(self, directory, **kw):
                if directory == blocked:
                    raise httpx.ReadTimeout("connection lost")
                return await super().ls(directory, **kw)

        drive = DisconnectedDrive(source, blocked + "/已有文件.mkv", other)
        with patch.object(main, "OL", drive):
            plan = await self.preview(path)
            self.assertEqual(plan["status"], "ready", plan["error"])
            self.assertEqual(plan["unreadable_directories"], [blocked])
            self.assertEqual({item["original_path"]: item["action"] for item in plan["plan"]},
                             {source: "conflict", other: "unchanged"})
            result = await self.confirm(plan["id"])
            self.assertEqual(result["items"], [])

    async def test_disconnected_root_reports_the_directory_and_disallows_confirmation(self):
        class OfflineDrive(TestDrive):
            async def ls(self, directory, **kw):
                raise httpx.ConnectError("connection refused")

        path = "/Quake/影视/电视剧"
        with patch.object(main, "OL", OfflineDrive()):
            plan = await self.preview(path)
        self.assertEqual(plan["status"], "failed")
        self.assertIn(path, plan["error"])
        self.assertIn("连接", plan["error"])
        confirm = await self.client.post(f"files/organize/{plan['id']}/apply", headers=self.auth)
        self.assertEqual(confirm.status_code, 409)

    async def test_failed_ai_batch_is_counted_alongside_successful_preview(self):
        path = "/Quake/影视/电影"
        files = [f"{path}/测试电影/{i:02}.mp4" for i in range(29)]
        self.model_results = {"28.mp4": ("测试电影", "movie", None, None)}
        original = self.provider_response

        def respond(request):
            if request.url.host == "model.test" and b"00.mp4" in request.content:
                return httpx.Response(503)
            return original(request)

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=respond), \
                patch.object(main, "OL", TestDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual(plan["status"], "ready")
        self.assertIn("6 个视频", plan["error"])
        self.assertIn("6 个样本", plan["error"])
        self.assertEqual(plan["skipped"], 28)
        self.assertEqual(plan["plan"][0]["original_path"], files[-1])

    async def test_timeout_is_retried_in_smaller_batches_and_recovered_files_are_not_counted_as_failed(self):
        path = "/Quake/影视/电影"
        files = [f"{path}/资源{i}/测试电影 (2024) 4K.mkv" for i in range(6)]
        self.model_results[basename(files[0])] = ("测试电影", "movie", None, None)
        attempts = []
        original = self.provider_response

        def respond(request):
            if request.url.host == "model.test":
                entries = json.loads(json.loads(request.content)["messages"][-1]["content"])["files"]
                attempts.append((len(entries), request.extensions["timeout"]["read"]))
                if len(entries) > 3 or len(entries) == 3 and entries[0]["path"].startswith("资源0/"):
                    raise httpx.ReadTimeout("upstream timed out")
            return original(request)

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=respond), \
                patch.object(main, "OL", TestDrive(*files)):
            plan = await self.preview(path)
        self.assertEqual([n for n, _ in attempts], [6, 3, 1, 1, 1, 3])
        self.assertGreater(attempts[0][1], 30)
        self.assertEqual(plan["progress"]["ai_errors"], 0)
        self.assertEqual(len(plan["plan"]), 6)
        self.assertTrue(all(row["action"] == "conflict" for row in plan["plan"]))

    async def test_quark_confirmation_skips_a_file_replaced_at_the_same_path(self):
        from app.clients import OpenList

        self.native_drive = drive = NativeQuarkFixture()
        self.model_results = {basename(drive.original): ("测试电影", "movie", None, None)}
        with patch.object(main, "OL", OpenList()):
            plan = await self.preview(drive.path)
            drive.entries["replacement"] = drive.entries.pop("video")
            result = await self.confirm(plan["id"])

        self.assertEqual(drive.writes, [])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["skipped"], 1)

    async def test_conflicting_episode_names_and_existing_versions_are_left_in_place(self):
        path = "/Quake/影视/电视剧"
        conflicting = path + "/测试剧集 第二季/错季.S01E01.mp4"
        duplicate = path + "/测试剧集S01/E01.1080p.mkv"
        ambiguous = path + "/测试剧集S02/2025.01.02.mp4"
        existing = path + "/测试剧集 (2024)/Season 01/测试剧集 (2024) - S01E01.mp4"
        drive = TestDrive(conflicting, duplicate, ambiguous, existing)
        self.model_results = {
            basename(conflicting): ("测试剧集", "tv", 2, 2),
            basename(duplicate): ("测试剧集", "tv", 1, 1),
            basename(ambiguous): ("测试剧集", "tv", 2, 2),
        }

        result = await self.organize(path, drive)

        self.assertEqual(result["items"], [])
        self.assertEqual(result["skipped"], 3)
        self.assertEqual(drive.files, {conflicting, duplicate, ambiguous, existing})

    async def test_conflicting_explicit_episode_evidence_is_excluded_from_preview(self):
        path = "/Quake/影视/电视剧/测试剧集 第二季"
        files = [path + "/" + name for name in (
            "1x02.mp4", "S02E02 S02E03.mp4", "2025.01.02 第9期下.mp4",
        )]
        self.model_results = {basename(name): ("测试剧集", "tv", 2, episode)
                              for name, episode in zip(files, (2, 2, 3))}
        drive = TestDrive(*files)
        with patch.object(main, "OL", drive):
            plan = await self.preview(path)

        self.assertEqual(plan["plan"], [])
        self.assertEqual(plan["skipped"], 3)

    async def test_keeps_a_tracked_episode_in_its_subscription_folder(self):
        path = "/Quake/影视/电视剧"
        folder = path + "/测试剧集S01"
        episode = folder + "/E01.1080p.mp4"
        drive = TestDrive(episode)
        self.model_results = {basename(episode): ("测试剧集", "tv", 1, 1)}
        subscription = main.core.add_subscribe("测试剧集 第一季", save_dir=folder)
        self.addCleanup(main.core.delete_subscribe, subscription)
        main.core.episodes.update(subscription, 1, 1, state="saved", file_id="protected", file_name=basename(episode))

        result = await self.organize(path, drive)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(drive.files, {episode})

    async def test_a_second_scan_keeps_the_first_batch_result_available(self):
        path = "/Quake/影视/电影"
        movie = path + "/测试电影 (2024).mkv"
        drive = TestDrive(movie)
        self.model_results = {basename(movie): ("测试电影", "movie", None, None)}

        with patch.object(main, "OL", drive):
            plan = await self.preview(path)
            result = await self.confirm(plan["id"])
            await self.preview(path)
            self.assertEqual(await self.get_run(plan["id"]), result)

    async def test_report_uses_the_actual_location_after_a_move_fails(self):
        path = "/Quake/影视/电影"
        movie = path + "/资源/测试电影 (2024) 4K.mkv"
        drive = TestDrive(movie)
        drive.move_error = True
        self.model_results = {basename(movie): ("测试电影", "movie", None, None)}

        result = await self.organize(path, drive)

        self.assertEqual(result["failed"], 1)
        after_rename = path + "/资源/测试电影 (2024).mkv"
        self.assertEqual(drive.files, {after_rename})
        self.assertEqual(result["items"], [{
            "original_name": "测试电影 (2024) 4K.mkv", "new_name": "测试电影 (2024).mkv",
            "original_path": movie, "new_path": after_rename,
        }])

    async def test_waits_for_queued_move_before_reporting_the_final_path(self):
        test_case = self

        class QueuedDrive(TestDrive):
            pending_move = None
            checks = 0

            async def move(self, source, target, names):
                self.pending_move = (source, target, names)
                return ["move-1"]

            async def move_task_finished(self, task_id):
                test_case.assertEqual(task_id, "move-1")
                self.checks += 1
                if self.checks == 1:
                    return False
                await super().move(*self.pending_move)
                return True

        path = "/Quake/影视/电影"
        movie = path + "/资源/测试电影 (2024) 4K.mkv"
        destination = path + "/测试电影 (2024)/测试电影 (2024).mkv"
        drive = QueuedDrive(movie)
        self.model_results = {basename(movie): ("测试电影", "movie", None, None)}

        result = await self.organize(path, drive)

        self.assertEqual(drive.checks, 2)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["items"][0]["new_path"], destination)
        self.assertEqual(drive.files, {destination})

    async def test_confirmation_rechecks_an_occupied_destination(self):
        path = "/Quake/影视/电影"
        movie = path + "/资源/测试电影 (2024) 4K.mkv"
        destination = path + "/测试电影 (2024)/测试电影 (2024).mkv"
        drive = TestDrive(movie)
        self.model_results = {basename(movie): ("测试电影", "movie", None, None)}

        with patch.object(main, "OL", drive):
            plan = await self.preview(path)
            self.assertEqual(plan["plan"][0]["action"], "change")
            await drive.mkdir(dirname(destination))
            drive.files.add(destination)
            result = await self.confirm(plan["id"])

        self.assertEqual(result["items"], [])
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(drive.files, {movie, destination})

    async def test_running_inside_a_canonical_season_renames_without_creating_a_second_show(self):
        path = "/Quake/影视/电视剧/测试剧集 (2024)/Season 02"
        episode = path + "/2025.01.02 第2期上.mp4"
        outside = "/Quake/影视/电视剧/测试剧集S02/2025.01.02 第2期下.mp4"
        drive = TestDrive(episode, outside)
        self.model_results = {basename(episode): ("测试剧集", "tv", 2, 2)}

        result = await self.organize(path, drive)

        self.assertEqual(result["items"][0]["new_path"], path + "/测试剧集 (2024) - S02E02.mp4")
        self.assertEqual(drive.files, {path + "/测试剧集 (2024) - S02E02.mp4", outside})

    async def test_ai_unavailable_makes_no_cloud_changes(self):
        path = "/Quake/影视/电影"
        movie = path + "/测试电影 (2024) 4K.mkv"
        drive = TestDrive(movie)
        self.allow_model = False

        result = await self.organize(path, drive)

        self.assertEqual(result["status"], "failed")
        self.assertIn("AI", result["error"])
        self.assertEqual(result["items"], [])
        self.assertEqual(drive.files, {movie})
        self.assertEqual(drive.directories, {"/Quake", "/Quake/影视", path})

    async def test_requires_authentication_and_rejects_relative_path_components(self):
        unauthenticated = await self.client.post("files/organize", json={"path": "/Quake/影视"})
        self.assertEqual(unauthenticated.status_code, 401)
        traversal = await self.client.post(
            "files/organize", headers=self.auth, json={"path": "/Quake/影视/../个人文件"},
        )
        self.assertEqual(traversal.status_code, 422)

    async def test_deduplicates_tmdb_same_year_duplicates_and_dominating_canonical_hit(self):
        path = "/Quake/影视/电视剧"
        files = [
            f"{path}/米奇妙妙屋/第5季/米奇妙妙屋.S05E10.mp4",
            f"{path}/螺丝钉/螺丝钉.S01E104.mp4",
        ]
        search_map = {
            "米奇妙妙屋": [
                {"id": 3934, "title": "米奇妙妙屋", "original_title": "Mickey Mouse Clubhouse",
                 "year": "2006", "media": "tv", "vote_count": 399, "popularity": 54.0},
                {"id": 232869, "title": "米奇妙妙屋+", "original_title": "Mickey Mouse Clubhouse+",
                 "year": "2025", "media": "tv", "vote_count": 17, "popularity": 17.2},
                {"id": 300847, "title": "米奇妙妙屋", "original_title": "米奇妙妙屋",
                 "year": "2006", "media": "tv", "vote_count": 0, "popularity": 0.66},
            ],
            "螺丝钉": [
                {"id": 46105, "title": "螺丝钉", "original_title": "Фиксики",
                 "year": "2011", "media": "tv", "vote_count": 19, "popularity": 16.0},
                {"id": 245550, "title": "螺丝钉", "original_title": "Винт",
                 "year": "2015", "media": "tv", "vote_count": 0, "popularity": 0.48},
            ],
        }
        seasons_map = {
            (3934, 5): [],  # TMDB missing Season 5 -> fallback accepts explicit 米奇妙妙屋.S05E10
            (46105, 1): [{"episode_number": 104, "name": "第104集"}],
        }

        async def mock_search(query, page=1, language="zh-CN"):
            return search_map.get(query, [])

        async def mock_season(ident, season):
            return {"season_number": season, "episodes": seasons_map.get((ident, season), [])}

        with (
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", TestDrive(*files)),
        ):
            plan = await self.preview(path)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["new_path"] for row in plan["plan"]}, {
            f"{path}/米奇妙妙屋 (2006)/Season 05/米奇妙妙屋 (2006) - S05E10.mp4",
            f"{path}/螺丝钉 (2011)/Season 01/螺丝钉 (2011) - S01E104.mp4",
        })
        self.assertEqual(self.model_batches, [])

    async def test_recognizes_english_alias_obfuscated_franchise_and_date_inferred_variety_episodes(self):
        library = "/Quake/影视"
        files = [
            f"{library}/电影/A.Little.Red.Flower.2020.2160p.mp4",
            f"{library}/电影/J）惊丨蛰丨无丨声（2026）/2026.2160p.mkv",
            f"{library}/电影/哆啦A梦剧场版/01.大雄的恐龙.1980.mp4",
            f"{library}/电视剧/五哈第六集/2026-05-23 第8期上.mp4",
            f"{library}/电视剧/五哈第六集/武.号-2026.第六季22集.mp4",
        ]
        self.model_results = {
            "A.Little.Red.Flower.2020.2160p.mp4": ("A Little Red Flower", "movie"),
            "2026.2160p.mkv": ("惊蛰无声", "movie"),
            "01.大雄的恐龙.1980.mp4": ("大雄的恐龙", "movie"),
            "2026-05-23 第8期上.mp4": ("哈哈哈哈哈", "tv"),
        }

        async def mock_search(query, page=1, language="zh-CN"):
            if query == "A Little Red Flower":
                if language == "en-US":
                    return [{"id": 716815, "title": "A Little Red Flower", "original_title": "送你一朵小红花",
                             "year": "2020", "media": "movie", "vote_count": 49, "popularity": 1.5}]
                return [{"id": 716815, "title": "送你一朵小红花", "original_title": "送你一朵小红花",
                         "year": "2020", "media": "movie", "vote_count": 49, "popularity": 1.5}]
            if query == "惊蛰无声":
                return [{"id": 1447971, "title": "惊蛰无声", "original_title": "惊蛰无声", "year": "2026", "media": "movie"}]
            if query == "大雄的恐龙":
                return [{"id": 64789, "title": "哆啦A梦：大雄的恐龙", "original_title": "映画ドラえもん のび太の恐竜",
                         "year": "1980", "media": "movie"}]
            if query == "哈哈哈哈哈":
                return [{"id": 112732, "title": "哈哈哈哈哈", "original_title": "哈哈哈哈哈", "year": "2020", "media": "tv"}]
            return []

        async def mock_alt(media, ident):
            return ["五哈", "5哈"] if ident == 112732 else []

        async def mock_detail(media, ident):
            if ident == 112732:
                return {"id": 112732, "seasons": [
                    {"season_number": 5, "air_date": "2025-04-12"},
                    {"season_number": 6, "air_date": "2026-04-04"},
                ]}
            return {}

        async def mock_season(ident, season):
            if (ident, season) == (112732, 6):
                return {"episodes": [
                    {"episode_number": 15, "name": "第8期上：五哈水枪大乱斗", "air_date": "2026-05-23"},
                    {"episode_number": 22, "name": "第11期下", "air_date": "2026-06-14"},
                ]}
            return {"episodes": []}

        with (
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "alternative_titles", side_effect=mock_alt),
            patch.object(main.TMDB, "detail", side_effect=mock_detail),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", TestDrive(*files)),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            files[0]: f"{library}/电影/送你一朵小红花 (2020)/送你一朵小红花 (2020).mp4",
            files[1]: f"{library}/电影/惊蛰无声 (2026)/惊蛰无声 (2026).mkv",
            files[2]: f"{library}/电影/哆啦A梦：大雄的恐龙 (1980)/哆啦A梦：大雄的恐龙 (1980).mp4",
            files[3]: f"{library}/电视剧/哈哈哈哈哈 (2020)/Season 06/哈哈哈哈哈 (2020) - S06E15.mp4",
            files[4]: f"{library}/电视剧/哈哈哈哈哈 (2020)/Season 06/哈哈哈哈哈 (2020) - S06E22.mp4",
        })
        # Two episode-marked files in 五哈第六集 collapse into a single AI sample.
        self.assertEqual(sum(len(batch) for batch in self.model_batches), 4)

    async def test_auto_cleans_empty_and_small_junk_old_directories_while_keeping_real_files(self):
        from app.clients import OpenList

        self.native_drive = drive = NativeQuarkFixture()
        del drive.entries["video"]
        old_parent = drive.path + "/旧电影合集"
        old_empty = old_parent + "/空壳目录"
        old_junk = old_parent + "/仅剩图片和压缩包"
        old_keep = old_parent + "/有个人笔记"
        drive.entries["old-parent"] = (old_parent, True)
        drive.entries["old-empty"] = (old_empty, True)
        drive.entries["old-junk"] = (old_junk, True)
        drive.entries["old-keep"] = (old_keep, True)
        drive.entries["m1"] = (old_empty + "/测试电影.2024.2160p.mkv", False)
        drive.entries["s1"] = (old_empty + "/[zmk.pw]测试电影.Ita.Eng.chs&eng.ass", False)
        drive.entries["m2"] = (old_junk + "/测试剧集.S01E01.mp4", False)
        drive.entries["j1"] = (old_junk + "/重点必看.jpg", False)
        drive.entries["j2"] = (old_junk + "/广告资源.zip", False)
        drive.entries["j3"] = (old_junk + "/season.nfo", False)
        drive.entries["m3"] = (old_keep + "/测试剧集.S02E02.mp4", False)
        drive.entries["note"] = (old_keep + "/个人笔记.txt", False)
        self.model_results["测试电影.2024.2160p.mkv"] = ("测试电影", "movie")

        with patch.object(main, "OL", OpenList()):
            plan = await self.preview(drive.path)
            self.assertEqual(plan["status"], "ready", plan["error"])
            result = await self.confirm(plan["id"])

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["failed"], 0)
        # Subtitle moved alongside movie, emptying old_empty so auto-cleanup removes it.
        self.assertEqual(drive.entries["m1"][0], drive.path + "/测试电影 (2024)/测试电影 (2024).mkv")
        self.assertEqual(drive.entries["s1"][0], drive.path + "/测试电影 (2024)/测试电影 (2024).chs&eng.ass")
        self.assertNotIn("old-empty", drive.entries)
        # Small jpg/zip/nfo junk files in old_junk are purged and old_junk is removed.
        self.assertNotIn("j1", drive.entries)
        self.assertNotIn("j2", drive.entries)
        self.assertNotIn("j3", drive.entries)
        self.assertNotIn("old-junk", drive.entries)
        # old_keep retains 个人笔记.txt so neither old_keep nor old_parent is deleted.
        self.assertIn("note", drive.entries)
        self.assertIn("old-keep", drive.entries)
        self.assertIn("old-parent", drive.entries)
        self.assertEqual(set(result["cleaned_directories"]), {old_empty, old_junk})
        self.assertEqual(result["retained_directories"], [old_keep])

    async def test_openlist_auto_cleanup_removes_nested_empty_and_junk_source_directories(self):
        class RemovableDrive(TestDrive):
            async def remove(self, parent, names):
                for name in names:
                    target = join(parent, name)
                    if target in self.files:
                        self.files.remove(target)
                    elif target in self.directories:
                        assert not any(dirname(p) == target for p in self.files | self.directories)
                        self.directories.remove(target)

        path = "/Quake/影视/电影"
        nested = path + "/套娃目录/子目录"
        movie = nested + "/测试电影 (2024) 4K.mkv"
        ad_zip = nested + "/免费资源.zip"
        poster = path + "/套娃目录/poster.jpg"
        drive = RemovableDrive(movie, ad_zip, poster)
        self.model_results[basename(movie)] = ("测试电影", "movie")

        result = await self.organize(path, drive)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["failed"], 0)
        self.assertEqual(set(result["cleaned_directories"]), {nested, path + "/套娃目录"})
        self.assertNotIn(ad_zip, drive.files)
        self.assertNotIn(poster, drive.files)
        self.assertNotIn(nested, drive.directories)
        self.assertNotIn(path + "/套娃目录", drive.directories)

    def test_disposable_junk_guard_protects_large_archives_subtitles_and_disguised_videos(self):
        from app import organize_cleanup

        self.assertIsNotNone(organize_cleanup._disposable_files(
            [{"file_name": "poster.jpg", "size": 150_000}, {"file_name": "ad.zip", "size": 500},
             {"file_name": "season.nfo", "size": 1200}, {"file_name": "社区.docx", "size": 190_000}],
            is_quark=True,
        ))
        self.assertIsNone(organize_cleanup._disposable_files(
            [{"file_name": "real-archive.zip", "size": 20 * 1024 * 1024}], is_quark=True,
        ))
        self.assertIsNone(organize_cleanup._disposable_files(
            [{"file_name": "蜡笔小新.S02E836.mp4重命名删除后面", "size": 90 * 1024 * 1024}], is_quark=True,
        ))
        self.assertIsNone(organize_cleanup._disposable_files(
            [{"file_name": "movie.srt", "size": 50_000}], is_quark=True,
        ))
        self.assertIsNone(organize_cleanup._disposable_files(
            [{"file_name": f"photo_{i}.jpg", "size": 500_000} for i in range(20)], is_quark=True,
        ))

    async def test_in_place_ai_organize_syncs_tracked_subscription_episode_and_history_names(self):
        save_dir = "/影视/电视剧/测试剧集 (2024)/Season 02"
        mounted_dir = "/Quake" + save_dir
        old_name = "2025.01.02 第2期上.mp4"
        new_name = "测试剧集 (2024) - S02E02.mp4"
        episode = f"{mounted_dir}/{old_name}"
        drive = TestDrive(episode)
        self.model_results[old_name] = ("测试剧集", "tv", 2, 2)
        sid = main.core.add_subscribe("测试剧集 第二季", save_dir=save_dir, season=2)
        self.addCleanup(main.core.delete_subscribe, sid)
        main.core.episodes.update(
            sid, 2, 2, recognized_at=1000.0, state="saved", file_id="fid-ep2",
            file_name=old_name, target_dir=save_dir, resolution=2160, watermark="unknown",
        )

        result = await self.organize(mounted_dir, drive)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["failed"], 0)
        ep = main.core.episodes.get(sid, 2, 2)
        self.assertEqual(ep["file_name"], new_name)
        row = main.core._conn.execute(
            "SELECT filename, target_path FROM subscription_history WHERE subscribe_id=? AND episode_number=?",
            (sid, 2),
        ).fetchone()
        self.assertEqual((row[0], row[1]), (new_name, f"{save_dir}/{new_name}"))

    async def test_quark_files_stale_ls_cannot_clobber_concurrent_mkdir_or_rename(self):
        from pathlib import PurePosixPath
        from app.clients import QuarkMount
        from app.quark_files import QuarkFiles

        mount = QuarkMount("http://ol", "1", PurePosixPath("/QuarkTV"), "root-fid", "cookie")
        qf = QuarkFiles(mount)
        tree = {
            "root-fid": [{"fid": "movies-fid", "file_name": "电影", "dir": True}],
            "movies-fid": [{"fid": "src-fid", "file_name": "旧目录", "dir": True}],
            "src-fid": [{"fid": "vid-fid", "file_name": "orig.mkv", "dir": False, "size": 100}],
        }
        stale_started = asyncio.Event()
        release_stale = asyncio.Event()
        hold_stale = False
        moved = []

        async def fake_ls(fid):
            rows = [dict(r) for r in tree[fid]]
            if hold_stale and fid == "movies-fid" and not stale_started.is_set():
                stale_started.set()
                await release_stale.wait()
            return rows

        async def fake_mkdir(parent_fid, name):
            new_fid = f"dir-{name}"
            tree[parent_fid].append({"fid": new_fid, "file_name": name, "dir": True})
            tree[new_fid] = []
            return new_fid

        async def fake_rename(fid, name):
            for items in tree.values():
                for item in items:
                    if item["fid"] == fid:
                        item["file_name"] = name
                        return

        async def fake_start_move(fids, dst_fid):
            moved.append((list(fids), dst_fid))
            for fid in fids:
                for items in tree.values():
                    for idx, item in enumerate(items):
                        if item["fid"] == fid:
                            tree[dst_fid].append(items.pop(idx))
                            break
            return "move-1"

        qf.quark.ls = fake_ls
        qf.quark.mkdir = fake_mkdir
        qf.quark.rename = fake_rename
        qf.quark.start_move = fake_start_move

        # Prime mount -> 电影 and src-fid listings.
        await qf.ls("/QuarkTV")
        await qf.ls("/QuarkTV/电影")
        await qf.ls("/QuarkTV/电影/旧目录")

        # Worker B starts ls("/QuarkTV/电影") BEFORE Worker A calls mkdir().
        hold_stale = True
        stale_ls_task = asyncio.create_task(qf.ls("/QuarkTV/电影"))
        await asyncio.wait_for(stale_started.wait(), timeout=1)

        # Worker A creates target folder and renames file.
        await qf.mkdir("/QuarkTV/电影/杀死比尔2 (2004)")
        await qf.rename("/QuarkTV/电影/旧目录/orig.mkv", "杀死比尔2 (2004).mkv")

        # Worker B's stale ls("/QuarkTV/电影") returns AFTER mkdir without the new folder.
        release_stale.set()
        stale_rows = await asyncio.wait_for(stale_ls_task, timeout=1)
        self.assertTrue(any(r["name"] == "杀死比尔2 (2004)" for r in stale_rows))

        # Worker A now moves the renamed file into the newly created folder — must NOT raise 404/409!
        tasks = await qf.move("/QuarkTV/电影/旧目录", "/QuarkTV/电影/杀死比尔2 (2004)", ["杀死比尔2 (2004).mkv"])
        self.assertEqual(tasks, ["move-1"])
        self.assertEqual(moved, [(["vid-fid"], "dir-杀死比尔2 (2004)")])

    async def test_quark_files_stale_ls_cannot_revert_concurrent_rename_before_move(self):
        from pathlib import PurePosixPath
        from app.clients import QuarkMount
        from app.quark_files import QuarkFiles

        mount = QuarkMount("http://ol", "1", PurePosixPath("/QuarkTV"), "root-fid", "cookie")
        qf = QuarkFiles(mount)
        tree = {
            "root-fid": [
                {"fid": "vid-fid", "file_name": "raw.mp4", "dir": False, "size": 100},
                {"fid": "dst-fid", "file_name": "目标目录", "dir": True},
            ],
            "dst-fid": [],
        }
        stale_started = asyncio.Event()
        release_stale = asyncio.Event()
        moved = []

        async def fake_ls(fid):
            rows = [dict(r) for r in tree[fid]]
            if fid == "root-fid" and not stale_started.is_set() and qf._listings:
                stale_started.set()
                await release_stale.wait()
            return rows

        async def fake_rename(fid, name):
            for item in tree["root-fid"]:
                if item["fid"] == fid:
                    item["file_name"] = name

        async def fake_start_move(fids, dst_fid):
            moved.append((list(fids), dst_fid))
            return "move-2"

        qf.quark.ls = fake_ls
        qf.quark.rename = fake_rename
        qf.quark.start_move = fake_start_move

        await qf.ls("/QuarkTV")
        stale_ls_task = asyncio.create_task(qf.ls("/QuarkTV"))
        await asyncio.wait_for(stale_started.wait(), timeout=1)

        await qf.rename("/QuarkTV/raw.mp4", "送你一朵小红花 (2020).mp4")
        release_stale.set()
        await asyncio.wait_for(stale_ls_task, timeout=1)

        tasks = await qf.move("/QuarkTV", "/QuarkTV/目标目录", ["送你一朵小红花 (2020).mp4"])
        self.assertEqual(tasks, ["move-2"])
        self.assertEqual(moved, [(["vid-fid"], "dst-fid")])

    async def test_ignores_empty_placeholder_season_and_matches_exact_short_episode_titles(self):
        library = "/Quake/影视"
        folder = f"{library}/电视剧/宝宝巴士/宝宝巴士之神奇简笔画"
        files = [
            f"{folder}/玉米.mp4",
            f"{folder}/树.mp4",
            f"{folder}/向日葵.mp4",
            f"{folder}/玉米大冒险.mp4",  # must not substring-match 2-char title "玉米"
            f"{folder}/重复.mp4",  # duplicate short title in catalog must stay skipped
            f"{library}/电视剧/空季编号剧/02.mp4",  # _folder_episode path with empty S2
            f"{library}/电视剧/真实多季剧/玉米.mp4",  # real multi-season show must not collapse to S1
        ]

        async def mock_search(query, page=1, language="zh-CN"):
            hits = {
                "宝宝巴士之神奇简笔画": [{"id": 246169, "title": "宝宝巴士之神奇简笔画",
                                   "original_title": "宝宝巴士之神奇简笔画", "year": "2016", "media": "tv"}],
                "空季编号剧": [{"id": 246170, "title": "空季编号剧",
                             "original_title": "空季编号剧", "year": "2020", "media": "tv"}],
                "真实多季剧": [{"id": 246171, "title": "真实多季剧",
                             "original_title": "真实多季剧", "year": "2021", "media": "tv"}],
            }
            return hits.get(query, [])

        async def mock_detail(media, ident):
            if ident in (246169, 246170):
                return {"id": ident, "seasons": [
                    {"season_number": 1, "episode_count": 55, "air_date": "2016-10-14"},
                    {"season_number": 2, "episode_count": 0, "air_date": ""},
                ]}
            if ident == 246171:
                return {"id": ident, "seasons": [
                    {"season_number": 1, "episode_count": 10, "air_date": "2021-01-01"},
                    {"season_number": 2, "episode_count": 10, "air_date": "2022-01-01"},
                ]}
            return {}

        async def mock_season(ident, season):
            if (ident, season) == (246169, 1):
                return {"episodes": [
                    {"episode_number": 1, "name": "玉米", "air_date": "2016-10-14"},
                    {"episode_number": 16, "name": "向日葵", "air_date": ""},
                    {"episode_number": 45, "name": "树", "air_date": ""},
                    {"episode_number": 49, "name": "椰子树", "air_date": ""},
                    {"episode_number": 50, "name": "重复", "air_date": ""},
                    {"episode_number": 51, "name": "重复", "air_date": ""},
                ]}
            if (ident, season) == (246170, 1):
                return {"episodes": [
                    {"episode_number": 1, "name": "第1集"},
                    {"episode_number": 2, "name": "第2集"},
                ]}
            if (ident, season) in ((246171, 1), (246171, 2)):
                return {"episodes": [{"episode_number": 1, "name": "玉米"}]}
            return {"episodes": []}

        original_respond = self.provider_response

        def respond(request):
            if request.url.host == "model.test":
                body = json.loads(json.loads(request.content)["messages"][-1]["content"])
                if "episodes" in body:
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": json.dumps({"matches": []}, ensure_ascii=False)}}],
                    })
                entries = body["files"]
                works = []
                for entry in entries:
                    if entry["path"].startswith("电视剧/真实多季剧/"):
                        works.append({"ids": [entry["id"]], "title": "真实多季剧", "kind": "tv"})
                    elif entry["path"].startswith("电视剧/宝宝巴士/宝宝巴士之神奇简笔画/"):
                        works.append({"ids": [entry["id"]], "title": "宝宝巴士之神奇简笔画", "kind": "tv"})
                return httpx.Response(200, json={
                    "choices": [{"message": {"content": json.dumps({"works": works}, ensure_ascii=False)}}],
                })
            return original_respond(request)

        with (
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=respond),
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "detail", side_effect=mock_detail),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", TestDrive(*files)),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            files[0]: f"{library}/电视剧/宝宝巴士之神奇简笔画 (2016)/Season 01/宝宝巴士之神奇简笔画 (2016) - S01E01.mp4",
            files[1]: f"{library}/电视剧/宝宝巴士之神奇简笔画 (2016)/Season 01/宝宝巴士之神奇简笔画 (2016) - S01E45.mp4",
            files[2]: f"{library}/电视剧/宝宝巴士之神奇简笔画 (2016)/Season 01/宝宝巴士之神奇简笔画 (2016) - S01E16.mp4",
            files[5]: f"{library}/电视剧/空季编号剧 (2020)/Season 01/空季编号剧 (2020) - S01E02.mp4",
        })
        self.assertEqual(plan["skipped"], 3)
        self.assertEqual({item["path"] for item in plan["unrecognized"]}, {files[3], files[4], files[6]})
        self.assertTrue(all(item["reason"] for item in plan["unrecognized"]))

    async def test_preview_reports_unrecognized_files_with_specific_reasons(self):
        library = "/Quake/影视"
        unchanged = f"{library}/电影/测试电影 (2024)/测试电影 (2024).mkv"
        ambiguous = f"{library}/电视剧/重名剧/重名剧.S01E01.mp4"
        extra = f"{library}/电影/测试电影/预告片.mp4"
        unknown = f"{library}/电影/随手拍.mp4"
        drive = TestDrive(unchanged, ambiguous, extra, unknown)
        self.model_results = {
            "预告片.mp4": ("测试电影", "movie"),
        }

        async def mock_search(query, page=1, language="zh-CN"):
            if query == "重名剧":
                return [
                    {"id": 301, "title": "重名剧", "original_title": "重名剧", "year": "1999", "media": "tv"},
                    {"id": 302, "title": "重名剧", "original_title": "重名剧", "year": "2020", "media": "tv"},
                ]
            if query == "测试电影":
                return [{"id": 200, "title": "测试电影", "original_title": "测试电影", "year": "2024", "media": "movie"}]
            return []

        with patch.object(main.TMDB, "search_multi", side_effect=mock_search), patch.object(main, "OL", drive):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual([(row["original_path"], row["action"]) for row in plan["plan"]], [(unchanged, "unchanged")])
        unrecognized = {item["path"]: item for item in plan["unrecognized"]}
        self.assertEqual(set(unrecognized), {ambiguous, extra, unknown})
        self.assertIn("同名版本", unrecognized[ambiguous]["reason"])
        self.assertIn("花絮", unrecognized[extra]["reason"])
        self.assertIn("AI", unrecognized[unknown]["reason"])

    async def test_trusts_self_contained_titled_episode_season_over_mislabeled_wrapper_folder(self):
        library = "/Quake/影视"
        s04_in_s06 = f"{library}/电视剧/萌鸡小队 第5~6季 4K/萌鸡小队S06/萌鸡小队.S04E19.mp4"
        s06_in_s04 = f"{library}/电视剧/萌鸡小队 第5~6季 4K/萌鸡小队S04/萌鸡小队.S06E19.mkv"
        untrusted = f"{library}/电视剧/萌鸡小队 第5~6季 4K/萌鸡小队S06/错季.S04E19.mp4"
        drive = TestDrive(s04_in_s06, s06_in_s04, untrusted)
        self.model_results = {"错季.S04E19.mp4": ("萌鸡小队", "tv")}

        async def mock_search(query, page=1, language="zh-CN"):
            if query == "萌鸡小队":
                return [{"id": 85087, "title": "萌鸡小队", "original_title": "萌鸡小队",
                         "year": "2017", "media": "tv", "vote_count": 2, "popularity": 13.8}]
            return []

        async def mock_season(ident, season):
            if ident == 85087 and season in (4, 6):
                return {"episodes": [{"episode_number": 19, "name": f"第{season}季第19集"}]}
            return {"episodes": []}

        with (
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", drive),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            s04_in_s06: f"{library}/电视剧/萌鸡小队 (2017)/Season 04/萌鸡小队 (2017) - S04E19.mp4",
            s06_in_s04: f"{library}/电视剧/萌鸡小队 (2017)/Season 06/萌鸡小队 (2017) - S06E19.mkv",
        })
        self.assertEqual([item["path"] for item in plan["unrecognized"]], [untrusted])

    async def test_cross_season_title_lookup_and_ai_episode_list_matching_fallback(self):
        library = "/Quake/影视"
        folder = f"{library}/电视剧/宝宝巴士/宝宝巴士之奇妙汉字"
        s1_exact = f"{folder}/奇妙玩具店.mp4"
        s2_exact = f"{folder}/谁偷了月饼.mp4"
        s2_fuzzy = f"{folder}/找月饼小偷.mp4"  # resolved by AI using TMDB episode catalog
        generic_show = f"{library}/电视剧/宝宝巴士/宝宝巴士之奇妙的节日/冬至.mp4"
        dup_show = f"{library}/电视剧/宝宝巴士/宝宝巴士儿歌 3D版/上学歌_1920x1080_mp4hd3v2.mp4"
        drive = TestDrive(s1_exact, s2_exact, s2_fuzzy, generic_show, dup_show)
        ai_episode_requests = []

        async def mock_search(query, page=1, language="zh-CN"):
            hits = {
                "宝宝巴士之奇妙汉字": [{"id": 125514, "title": "宝宝巴士之奇妙汉字",
                                  "original_title": "宝宝巴士之奇妙汉字", "year": "2016", "media": "tv"}],
                "宝宝巴士之奇妙的节日": [{"id": 194946, "title": "宝宝巴士之奇妙的节日",
                                   "original_title": "宝宝巴士之奇妙的节日", "year": "2016", "media": "tv"}],
                "宝宝巴士儿歌 3D版": [{"id": 202327, "title": "宝宝巴士儿歌 3D版",
                                  "original_title": "宝宝巴士儿歌 3D版", "year": "2022", "media": "tv"}],
            }
            return hits.get(query, [])

        async def mock_detail(media, ident):
            if ident == 125514:
                return {"id": 125514, "seasons": [
                    {"season_number": 1, "episode_count": 2, "air_date": "2016-01-01"},
                    {"season_number": 2, "episode_count": 2, "air_date": "2016-07-01"},
                ]}
            if ident == 194946:
                return {"id": 194946, "seasons": [{"season_number": 1, "episode_count": 2, "air_date": "2016-09-13"}]}
            if ident == 202327:
                return {"id": 202327, "seasons": [{"season_number": 1, "episode_count": 2, "air_date": "2022-01-01"}]}
            return {}

        async def mock_season(ident, season):
            if (ident, season) == (125514, 1):
                return {"episodes": [
                    {"episode_number": 1, "name": "神奇的厨具"},
                    {"episode_number": 2, "name": "奇妙玩具店"},
                ]}
            if (ident, season) == (125514, 2):
                return {"episodes": [
                    {"episode_number": 5, "name": "炸弹风波"},
                    {"episode_number": 9, "name": "谁偷了月饼"},
                ]}
            if (ident, season) == (194946, 1):
                return {"episodes": [
                    {"episode_number": 1, "name": "第 1 集"},
                    {"episode_number": 2, "name": "第 2 集"},
                ]}
            if (ident, season) == (202327, 1):
                return {"episodes": [
                    {"episode_number": 11, "name": "上学歌"},
                    {"episode_number": 279, "name": "上学歌"},
                ]}
            return {"episodes": []}

        original_respond = self.provider_response

        def respond(request):
            if request.url.host == "model.test":
                body = json.loads(json.loads(request.content)["messages"][-1]["content"])
                if "episodes" in body:
                    ai_episode_requests.append(body)
                    matches = []
                    for entry in body["files"]:
                        if entry["path"].endswith("找月饼小偷.mp4"):
                            matches.append({"id": entry["id"], "season": 2, "episode": 9})
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": json.dumps({"matches": matches}, ensure_ascii=False)}}],
                    })
                works = []
                for entry in body["files"]:
                    if "宝宝巴士之奇妙汉字" in entry["path"]:
                        works.append({"ids": [entry["id"]], "title": "宝宝巴士之奇妙汉字", "kind": "tv"})
                    elif "宝宝巴士之奇妙的节日" in entry["path"]:
                        works.append({"ids": [entry["id"]], "title": "宝宝巴士之奇妙的节日", "kind": "tv"})
                    elif "宝宝巴士儿歌 3D版" in entry["path"]:
                        works.append({"ids": [entry["id"]], "title": "宝宝巴士儿歌 3D版", "kind": "tv"})
                return httpx.Response(200, json={
                    "choices": [{"message": {"content": json.dumps({"works": works}, ensure_ascii=False)}}],
                })
            return original_respond(request)

        with (
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=respond),
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "detail", side_effect=mock_detail),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", drive),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            s1_exact: f"{library}/电视剧/宝宝巴士之奇妙汉字 (2016)/Season 01/宝宝巴士之奇妙汉字 (2016) - S01E02.mp4",
            s2_exact: f"{library}/电视剧/宝宝巴士之奇妙汉字 (2016)/Season 02/宝宝巴士之奇妙汉字 (2016) - S02E09.mp4",
            s2_fuzzy: f"{library}/电视剧/宝宝巴士之奇妙汉字 (2016)/Season 02/宝宝巴士之奇妙汉字 (2016) - S02E09.mp4",
        })
        # Only the genuinely unmatched fuzzy file triggers the AI episode-list request.
        self.assertEqual(len(ai_episode_requests), 1)
        self.assertEqual(len(ai_episode_requests[0]["episodes"]), 4)
        unrec = {item["path"]: item["reason"] for item in plan["unrecognized"]}
        self.assertEqual(set(unrec), {generic_show, dup_show})
        self.assertIn("缺少集名", unrec[generic_show])
        self.assertIn("同名分集", unrec[dup_show])

    async def test_matches_zhi_franchise_alt_titles_taglines_embedded_year_and_loose_cjk(self):
        library = "/Quake/影视"
        files = [
            f"{library}/电视剧/新大头儿子小头爸爸 系列/新大头儿子小头爸爸/新大头儿子小头爸爸.S01E01.mp4",
            f"{library}/电视剧/新大头儿子小头爸爸 系列/新大头儿子和小头爸爸之秘密计划.mp4",
            f"{library}/电视剧/喜羊羊与灰太狼全系列合集/喜气羊羊过蛇年（2013）/喜气羊羊过蛇年-国语.mp4",
            f"{library}/电视剧/喜羊羊与灰太狼全系列合集/飞码奇遇记（2014）/飞码奇遇记.mkv",
            f"{library}/电视剧/哆啦A梦合集/26.新大雄的恐龙.2006.mp4",
            f"{library}/电视剧/哆啦A梦合集/27.大雄的新魔界大冒险之7个魔法师.2007.mp4",
            f"{library}/电视剧/哆啦A梦合集/32.大雄与奇迹之岛.2012.mp4",
            f"{library}/电视剧/哆啦A梦合集/43.大雄的宇宙小战争2021.mkv",
            f"{library}/电视剧/宝宝巴士/宝宝巴士之奇妙数学大冒险/宝宝巴士之奇妙数学大冒险.S01E01.mp4",
        ]
        self.model_results = {
            "新大头儿子和小头爸爸之秘密计划.mp4": ("新大头儿子和小头爸爸之秘密计划", "movie"),
            "喜气羊羊过蛇年-国语.mp4": ("喜羊羊与灰太狼之喜气羊羊过蛇年", "movie"),
            "飞码奇遇记.mkv": ("喜羊羊与灰太狼之飞马奇遇记", "movie"),
            "26.新大雄的恐龙.2006.mp4": ("哆啦A梦：新·大雄的恐龙", "movie"),
            "27.大雄的新魔界大冒险之7个魔法师.2007.mp4": ("哆啦A梦：大雄的新魔界大冒险之7个魔法师", "movie"),
            "32.大雄与奇迹之岛.2012.mp4": ("哆啦A梦：大雄与奇迹之岛", "movie"),
            "43.大雄的宇宙小战争2021.mkv": ("哆啦A梦：大雄的宇宙小战争2021", "movie"),
            "宝宝巴士之奇妙数学大冒险.S01E01.mp4": ("宝宝巴士之奇妙数学大冒险", "tv"),
        }

        async def mock_search(query, page=1, language="zh-CN"):
            hits = {
                "新大头儿子小头爸爸": [
                    {"id": 139122, "title": "新大头儿子和小头爸爸（真人版）", "original_title": "新大头儿子和小头爸爸（真人版）", "year": "2018", "media": "tv"},
                    {"id": 88954, "title": "新大头儿子和小头爸爸", "original_title": "新大头儿子和小头爸爸", "year": "2013", "media": "tv"},
                ],
                "新大头儿子和小头爸爸之秘密计划": [
                    {"id": 327825, "title": "新大头儿子和小头爸爸1：秘密计划", "original_title": "新大头儿子和小头爸爸1：秘密计划", "year": "2014", "media": "movie"},
                ],
                "喜羊羊与灰太狼之喜气羊羊过蛇年": [
                    {"id": 248080, "title": "喜羊羊与灰太狼之喜气羊羊过蛇年", "original_title": "喜羊羊与灰太狼之喜气羊羊过蛇年", "year": "2013", "media": "movie"},
                ],
                "喜羊羊与灰太狼之飞马奇遇记": [
                    {"id": 451606, "title": "喜羊羊与灰太狼之飞马奇遇记", "original_title": "喜羊羊与灰太狼之飞马奇遇记", "year": "2014", "media": "movie"},
                ],
                "哆啦A梦：新·大雄的恐龙": [
                    {"id": 682153, "title": "哆啦A梦：大雄的新恐龙", "original_title": "映画ドラえもん のび太の新恐竜", "year": "2020", "media": "movie"},
                    {"id": 70841, "title": "哆啦A梦：大雄的恐龙2006", "original_title": "映画ドラえもん のび太の恐竜2006", "year": "2006", "media": "movie"},
                ],
                "哆啦A梦：大雄的新魔界大冒险之7个魔法师": [
                    {"id": 52795, "title": "哆啦A梦：大雄的新魔界大冒险 ~7人的魔法使者~", "original_title": "映画ドラえもん のび太の新魔界大冒険", "year": "2007", "media": "movie"},
                ],
                "哆啦A梦：大雄与奇迹之岛": [
                    {"id": 160642, "title": "哆啦A梦：大雄与奇迹之岛 ~动物历险记~", "original_title": "映画ドラえもん のび太と奇跡の島", "year": "2012", "media": "movie"},
                ],
                "哆啦A梦：大雄的宇宙小战争2021": [
                    {"id": 782054, "title": "哆啦A梦：大雄的宇宙小战争2021", "original_title": "映画ドラえもん のび太の宇宙小戦争 2021", "year": "2022", "media": "movie"},
                ],
                "宝宝巴士之奇妙数学大冒险": [
                    {"id": 231265, "title": "宝宝巴士之奇妙数学大冒险", "original_title": "宝宝巴士之奇妙数学大冒险", "year": "", "media": "tv"},
                ],
            }
            return hits.get(query, [])

        async def mock_alt(media, ident):
            return {
                327825: ["新大头儿子和小头爸爸之秘密计划"],
                70841: ["哆啦A梦：新・大雄的恐龙"],
                52795: ["哆啦A梦：大雄的新魔界大冒险"],
            }.get(ident, [])

        async def mock_season(ident, season):
            if (ident, season) == (88954, 1):
                return {"episodes": [{"episode_number": 1, "name": "第1集"}]}
            return {"episodes": []}

        with (
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "alternative_titles", side_effect=mock_alt),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", TestDrive(*files)),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            files[0]: f"{library}/电视剧/新大头儿子和小头爸爸 (2013)/Season 01/新大头儿子和小头爸爸 (2013) - S01E01.mp4",
            files[1]: f"{library}/电影/新大头儿子和小头爸爸1：秘密计划 (2014)/新大头儿子和小头爸爸1：秘密计划 (2014).mp4",
            files[2]: f"{library}/电影/喜羊羊与灰太狼之喜气羊羊过蛇年 (2013)/喜羊羊与灰太狼之喜气羊羊过蛇年 (2013).mp4",
            files[3]: f"{library}/电影/喜羊羊与灰太狼之飞马奇遇记 (2014)/喜羊羊与灰太狼之飞马奇遇记 (2014).mkv",
            files[4]: f"{library}/电影/哆啦A梦：大雄的恐龙2006 (2006)/哆啦A梦：大雄的恐龙2006 (2006).mp4",
            files[5]: f"{library}/电影/哆啦A梦：大雄的新魔界大冒险 ~7人的魔法使者~ (2007)/哆啦A梦：大雄的新魔界大冒险 ~7人的魔法使者~ (2007).mp4",
            files[6]: f"{library}/电影/哆啦A梦：大雄与奇迹之岛 ~动物历险记~ (2012)/哆啦A梦：大雄与奇迹之岛 ~动物历险记~ (2012).mp4",
            files[7]: f"{library}/电影/哆啦A梦：大雄的宇宙小战争2021 (2022)/哆啦A梦：大雄的宇宙小战争2021 (2022).mkv",
        })
        unrec = {item["path"]: item["reason"] for item in plan["unrecognized"]}
        self.assertEqual(set(unrec), {files[8]})
        self.assertIn("缺少首播/上映年份", unrec[files[8]])

    async def test_disambiguates_ambiguous_base_title_using_more_specific_folder_title(self):
        library = "/Quake/影视"
        tv_pack = f"{library}/电视剧/哆啦A梦.TV版.全1850集/哆啦A梦/哆啦A梦.S01E01.mp4"
        tv_spaced = f"{library}/电视剧/哆啦A梦TV 版/Season 01/哆啦A梦.S01E02.mp4"
        explicit_2005 = f"{library}/电视剧/哆啦A梦 (2005)/哆啦A梦.S01E03.mp4"
        still_ambiguous = f"{library}/电视剧/全1850集/哆啦A梦.S01E04.mp4"
        drive = TestDrive(tv_pack, tv_spaced, explicit_2005, still_ambiguous)

        async def mock_search(query, page=1, language="zh-CN"):
            if query == "哆啦A梦":
                return [
                    {"id": 65733, "title": "哆啦A梦", "original_title": "ドラえもん", "year": "2005", "media": "tv", "vote_count": 268, "popularity": 504.6},
                    {"id": 57911, "title": "哆啦A梦", "original_title": "ドラえもん", "year": "1979", "media": "tv", "vote_count": 628, "popularity": 146.3},
                    {"id": 310751, "title": "哆啦A梦TV版", "original_title": "哆啦A梦TV版", "year": "1979", "media": "tv", "vote_count": 1, "popularity": 52.6},
                ]
            return []

        async def mock_season(ident, season):
            if season == 1 and ident in (310751, 65733):
                return {"episodes": [{"episode_number": i, "name": f"第{i}集"} for i in range(1, 5)]}
            return {"episodes": []}

        with (
            patch.object(main.TMDB, "search_multi", side_effect=mock_search),
            patch.object(main.TMDB, "season_detail", side_effect=mock_season),
            patch.object(main, "OL", drive),
        ):
            plan = await self.preview(library)

        self.assertEqual(plan["status"], "ready", plan["error"])
        self.assertEqual({row["original_path"]: row["new_path"] for row in plan["plan"]}, {
            tv_pack: f"{library}/电视剧/哆啦A梦TV版 (1979)/Season 01/哆啦A梦TV版 (1979) - S01E01.mp4",
            tv_spaced: f"{library}/电视剧/哆啦A梦TV版 (1979)/Season 01/哆啦A梦TV版 (1979) - S01E02.mp4",
            explicit_2005: f"{library}/电视剧/哆啦A梦 (2005)/Season 01/哆啦A梦 (2005) - S01E03.mp4",
        })
        self.assertEqual([item["path"] for item in plan["unrecognized"]], [still_ambiguous])




