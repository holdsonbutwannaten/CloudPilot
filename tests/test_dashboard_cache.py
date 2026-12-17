import asyncio
import importlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx


original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class DashboardCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.enterContext(patch.object(main.core, "DATA", Path(self.tmpdir.name)))
        main.core.set_setting("secret", "test-signing-key")
        main._dash_cache = None
        if main._dash_refresh_task is not None and not main._dash_refresh_task.done():
            main._dash_refresh_task.cancel()
            await asyncio.gather(main._dash_refresh_task, return_exceptions=True)
        main._dash_refresh_task = None

        self.auth = {"Authorization": f"Bearer {main.issue_token('admin')}"}
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test/api/v1/",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def asyncTearDown(self):
        if main._dash_refresh_task is not None and not main._dash_refresh_task.done():
            main._dash_refresh_task.cancel()
            await asyncio.gather(main._dash_refresh_task, return_exceptions=True)
        main._dash_refresh_task = None
        main._dash_cache = None

    async def test_serves_persisted_disk_snapshot_immediately_and_updates_in_background(self):
        old_ts = time.time() - 3600
        old_import_ts = time.time() - 1800
        cache_file = Path(self.tmpdir.name) / "dashboard_cache.json"
        cache_file.write_text(json.dumps({
            "updated_at": old_ts,
            "storage": {"available": True, "total": 1000, "used": 400, "free": 600, "percent": 40.0},
            "media": {
                "movie": 5, "tv": 10, "episode": 100, "music": 0,
                "movie_new": 1, "tv_new": 2, "episode_new": 3, "music_new": 0,
                "size": 100, "recent": [],
                "recent_imports": [{
                    "title": "旧剧集 (2024)",
                    "subtitle": "电视剧 · S01 · E01 · 500.00 MB",
                    "time_ago": "刚刚",
                    "ts": old_import_ts,
                    "path": "/Quake/影视/电视剧/旧剧集 (2024)",
                    "kind": "tv",
                }],
            },
        }), encoding="utf-8")

        gate = asyncio.Event()
        calls = 0

        async def slow_fetch():
            nonlocal calls
            calls += 1
            await gate.wait()
            return (
                {"available": True, "total": 2000, "used": 1000, "free": 1000, "percent": 50.0},
                {
                    "movie": 8, "tv": 15, "episode": 250, "music": 0,
                    "movie_new": 2, "tv_new": 3, "episode_new": 20, "music_new": 0,
                    "size": 500, "recent": [], "recent_imports": [],
                },
            )

        with patch.object(main, "_fetch_dashboard_cloud", side_effect=slow_fetch):
            r1 = await self.client.get("dashboard?refresh=true", headers=self.auth)
            self.assertEqual(r1.status_code, 200)
            d1 = r1.json()
            self.assertTrue(d1["cached"])
            self.assertTrue(d1["refreshing"])
            self.assertEqual(d1["storage"]["total"], 1000)
            self.assertEqual(d1["media"]["movie"], 5)
            self.assertEqual(d1["media"]["recent_imports"][0]["time_ago"], "30 分钟前")

            # A second request while refreshing must reuse the single-flight task
            r2 = await self.client.get("dashboard?refresh=true", headers=self.auth)
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.json()["refreshing"])
            await asyncio.sleep(0)
            self.assertEqual(calls, 1)

            # Release background refresh and wait for completion
            gate.set()
            if main._dash_refresh_task is not None:
                await main._dash_refresh_task

            r3 = await self.client.get("dashboard", headers=self.auth)
            self.assertEqual(r3.status_code, 200)
            d3 = r3.json()
            self.assertTrue(d3["cached"])
            self.assertFalse(d3["refreshing"])
            self.assertGreater(d3["updated_at"], old_ts)
            self.assertEqual(d3["storage"]["total"], 2000)
            self.assertEqual(d3["media"]["movie"], 8)
            self.assertEqual(d3["media"]["episode"], 250)

            persisted = json.loads(cache_file.read_text("utf-8"))
            self.assertEqual(persisted["storage"]["total"], 2000)
            self.assertEqual(persisted["media"]["episode"], 250)

    async def test_failed_refresh_preserves_previous_valid_snapshot(self):
        old_ts = time.time() - 300
        main._save_dashboard_cache(
            old_ts,
            {"available": True, "total": 6000, "used": 3000, "free": 3000, "percent": 50.0},
            {
                "movie": 12, "tv": 117, "episode": 4915, "music": 0,
                "movie_new": 2, "tv_new": 10, "episode_new": 27, "music_new": 0,
                "size": 0, "recent": [], "recent_imports": [],
            },
        )

        async def broken_fetch():
            return (
                {"available": False, "error": "quark timeout"},
                {**main._empty_media_stats(), "error": "openlist down"},
            )

        with patch.object(main, "_fetch_dashboard_cloud", side_effect=broken_fetch):
            resp = await self.client.get("dashboard?refresh=true&force=true&wait=true", headers=self.auth)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertTrue(data["cached"])
            self.assertFalse(data["refreshing"])
            self.assertEqual(data["storage"]["total"], 6000)
            self.assertEqual(data["media"]["episode"], 4915)
            self.assertAlmostEqual(data["updated_at"], old_ts, places=2)


if __name__ == "__main__":
    unittest.main()
