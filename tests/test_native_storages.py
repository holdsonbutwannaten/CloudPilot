import asyncio
import importlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx


original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class NativeStorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.enterContext(patch.object(main.core, "DATA", Path(self.tmpdir.name)))
        self.enterContext(patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request",
            side_effect=AssertionError("Unexpected external request during native storage test"),
        ))
        for item in main.core.list_storages():
            main.core.delete_storage(item["id"])
        for sub in main.core.list_subscribe():
            main.core.delete_subscribe(sub["id"])
        with main.core._lock, main.core._conn:
            main.core._conn.execute("DELETE FROM share_task")
        main.core.set_setting("secret", "test-signing-key")
        main.core.set_setting("storages_migrated", True)
        main.STORAGES.invalidate()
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
        for item in main.core.list_storages():
            main.core.delete_storage(item["id"])
        for sub in main.core.list_subscribe():
            main.core.delete_subscribe(sub["id"])
        with main.core._lock, main.core._conn:
            main.core._conn.execute("DELETE FROM share_task")
            main.core._conn.execute("DELETE FROM settings WHERE key='storages_migrated'")
        main.STORAGES.invalidate()

    async def test_driver_catalog_and_crud_secret_masking_and_primary_rebalance(self):
        drivers_resp = await self.client.get("storages/drivers", headers=self.auth)
        self.assertEqual(drivers_resp.status_code, 200)
        driver_ids = [d["id"] for d in drivers_resp.json()["drivers"]]
        self.assertEqual(driver_ids, ["quark", "baidu", "aliyun"])

        # 1) Create first mount (Quark) -> auto-promoted to primary
        r1 = await self.client.post("storages", headers=self.auth, json={
            "name": "夸克主盘",
            "driver": "quark",
            "mount_path": "/夸克网盘",
            "movie_dir": "/影视/电影",
            "tv_dir": "/影视/剧集",
            "addition": {"cookie": "secret-quark-cookie=123", "root_folder_id": "0"},
        })
        self.assertEqual(r1.status_code, 200)
        quark_mount = r1.json()["item"]
        self.assertTrue(quark_mount["is_primary"])
        self.assertEqual(quark_mount["movie_dir"], "/影视/电影")
        self.assertEqual(quark_mount["tv_dir"], "/影视/剧集")
        self.assertNotIn("cookie", quark_mount["addition"])
        self.assertIn("cookie", quark_mount["secret_fields_set"])

        # Overlapping mount_path rejected
        dup = await self.client.post("storages", headers=self.auth, json={
            "name": "重复挂载",
            "driver": "quark",
            "mount_path": "/夸克网盘/子目录",
            "addition": {"cookie": "another=1"},
        })
        self.assertEqual(dup.status_code, 409)

        # 2) Create second mount (Baidu)
        r2 = await self.client.post("storages", headers=self.auth, json={
            "name": "百度资源盘",
            "driver": "baidu",
            "mount_path": "/百度网盘",
            "movie_dir": "/Movies",
            "tv_dir": "/TV",
            "addition": {"auth_mode": "cookie", "cookie": "BDUSS=abc; STOKEN=def", "root_folder_path": "/"},
        })
        self.assertEqual(r2.status_code, 200)
        baidu_mount = r2.json()["item"]
        self.assertFalse(baidu_mount["is_primary"])
        self.assertNotIn("cookie", baidu_mount["addition"])
        self.assertIn("cookie", baidu_mount["secret_fields_set"])

        # 3) Update Baidu mount without re-sending secret -> preserves saved cookie
        u2 = await self.client.put(f"storages/{baidu_mount['id']}", headers=self.auth, json={
            "name": "百度影视盘",
            "driver": "baidu",
            "mount_path": "/百度网盘",
            "movie_dir": "/电影库",
            "tv_dir": "/剧集库",
            "is_primary": False,
            "disabled": False,
            "order": 1,
            "cache_expiration": 30,
            "addition": {"auth_mode": "cookie", "root_folder_path": "/"},
        })
        self.assertEqual(u2.status_code, 200)
        self.assertIn("cookie", u2.json()["item"]["secret_fields_set"])
        saved_raw = json.loads(main.core.get_storage(baidu_mount["id"])["addition"])
        self.assertEqual(saved_raw["cookie"], "BDUSS=abc; STOKEN=def")

        # 4) Switch primary to Baidu
        p = await self.client.post(f"storages/{baidu_mount['id']}/primary", headers=self.auth)
        self.assertEqual(p.status_code, 200)
        self.assertTrue(p.json()["item"]["is_primary"])
        self.assertEqual(main.STORAGES.primary_mount()["id"], baidu_mount["id"])

        # 5) Disable Baidu -> primary auto-rebalances back to Quark
        t = await self.client.post(f"storages/{baidu_mount['id']}/toggle", headers=self.auth, json={"disabled": True})
        self.assertEqual(t.status_code, 200)
        self.assertTrue(t.json()["item"]["disabled"])
        self.assertEqual(main.STORAGES.primary_mount()["id"], quark_mount["id"])

    async def test_file_manager_lists_all_enabled_mounts_and_browses_natively_without_openlist(self):
        await self.client.post("storages", headers=self.auth, json={
            "name": "夸克主盘",
            "driver": "quark",
            "mount_path": "/夸克网盘",
            "movie_dir": "/影视/电影",
            "tv_dir": "/影视/电视剧",
            "addition": {"cookie": "quark-ck=1", "root_folder_id": "0"},
        })
        await self.client.post("storages", headers=self.auth, json={
            "name": "百度网盘",
            "driver": "baidu",
            "mount_path": "/百度网盘",
            "movie_dir": "/Movies",
            "tv_dir": "/Shows",
            "addition": {"auth_mode": "cookie", "cookie": "BDUSS=b1; STOKEN=s1", "root_folder_path": "/"},
        })
        await self.client.post("storages", headers=self.auth, json={
            "name": "阿里云盘",
            "driver": "aliyun",
            "mount_path": "/阿里云盘",
            "movie_dir": "/电影",
            "tv_dir": "/电视剧",
            "addition": {"auth_mode": "web_token", "access_token": "ali-tok", "drive_type": "resource", "root_folder_id": "root"},
        })

        # Root '/' lists all 3 mounts without making any external request
        root_resp = await self.client.get("files?path=/", headers=self.auth)
        self.assertEqual(root_resp.status_code, 200)
        root_items = root_resp.json()["items"]
        self.assertEqual({it["path"] for it in root_items}, {"/夸克网盘", "/百度网盘", "/阿里云盘"})
        self.assertTrue(all(it["is_mount"] for it in root_items))

        # Native browse inside Quark, Baidu, and Aliyun
        def upstream(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            path = request.url.path
            if host == "drive-pc.quark.cn" and path.endswith("/file/sort"):
                self.assertEqual(request.headers["cookie"], "quark-ck=1")
                return httpx.Response(200, json={
                    "status": 200, "code": 0,
                    "data": {"list": [{"fid": "q1", "file_name": "影视", "dir": True, "size": 0}]},
                })
            if host == "pan.baidu.com" and path == "/api/list":
                self.assertEqual(request.headers["cookie"], "BDUSS=b1; STOKEN=s1")
                return httpx.Response(200, json={
                    "errno": 0,
                    "list": [{"fs_id": 1001, "server_filename": "Movies", "isdir": 1, "size": 0}],
                })
            if host == "api.alipan.com" and path == "/v2/user/get":
                return httpx.Response(200, json={"resource_drive_id": "res-drive-1"})
            if host == "api.alipan.com" and path == "/adrive/v3/file/list":
                return httpx.Response(200, json={
                    "items": [{"file_id": "a1", "name": "电影", "type": "folder", "size": 0}],
                    "next_marker": "",
                })
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            q_ls = await self.client.get("files?path=/夸克网盘", headers=self.auth)
            self.assertEqual(q_ls.status_code, 200)
            self.assertEqual([i["name"] for i in q_ls.json()["items"]], ["影视"])

            b_ls = await self.client.get("files?path=/百度网盘", headers=self.auth)
            self.assertEqual(b_ls.status_code, 200)
            self.assertEqual([i["name"] for i in b_ls.json()["items"]], ["Movies"])

            a_ls = await self.client.get("files?path=/阿里云盘", headers=self.auth)
            self.assertEqual(a_ls.status_code, 200)
            self.assertEqual([i["name"] for i in a_ls.json()["items"]], ["电影"])

            # Draft live directory picker works before saving a mount
            browse = await self.client.post("storages/browse", headers=self.auth, json={
                "driver": "baidu",
                "addition": {"auth_mode": "cookie", "cookie": "BDUSS=b1; STOKEN=s1", "root_folder_path": "/"},
                "path": "/",
            })
            self.assertEqual(browse.status_code, 200)
            self.assertEqual(browse.json()["items"][0]["path"], "/Movies")

        # Deleting a mount root via File Manager is refused cleanly
        bad_del = await self.client.post("files/delete", headers=self.auth, json={"path": "/夸克网盘"})
        self.assertEqual(bad_del.status_code, 400)

    async def test_dashboard_displays_primary_drive_capacity_and_switches_when_primary_changes(self):
        q = (await self.client.post("storages", headers=self.auth, json={
            "name": "夸克主盘",
            "driver": "quark",
            "mount_path": "/夸克网盘",
            "movie_dir": "/影视/电影",
            "tv_dir": "/影视/电视剧",
            "addition": {"cookie": "quark-ck=1"},
        })).json()["item"]
        b = (await self.client.post("storages", headers=self.auth, json={
            "name": "百度网盘",
            "driver": "baidu",
            "mount_path": "/百度网盘",
            "movie_dir": "/Movies",
            "tv_dir": "/Shows",
            "addition": {"auth_mode": "cookie", "cookie": "BDUSS=b1; STOKEN=s1"},
        })).json()["item"]

        def upstream(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            path = request.url.path
            if host == "drive-pc.quark.cn" and path.endswith("/member"):
                return httpx.Response(200, json={
                    "status": 200, "code": 0,
                    "data": {"total_capacity": 6000, "use_capacity": 3000, "member_type": "SVIP"},
                })
            if host == "drive-pc.quark.cn" and path.endswith("/file/sort"):
                return httpx.Response(200, json={"status": 200, "code": 0, "data": {"list": []}})
            if host == "pan.baidu.com" and path == "/api/quota":
                return httpx.Response(200, json={"errno": 0, "total": 10000, "used": 2500})
            if host == "pan.baidu.com" and path == "/api/list":
                return httpx.Response(200, json={"errno": 0, "list": []})
            raise AssertionError(f"Unexpected request: {request.url}")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            d1 = (await self.client.get("dashboard?force=true&wait=true", headers=self.auth)).json()
            self.assertEqual(d1["storage"]["storage_id"], q["id"])
            self.assertEqual(d1["storage"]["total"], 6000)
            self.assertEqual(d1["storage"]["percent"], 50.0)
            self.assertEqual(d1["connections"]["primary_storage"]["id"], q["id"])

            # Switch primary to Baidu -> Dashboard capacity switches to Baidu!
            await self.client.post(f"storages/{b['id']}/primary", headers=self.auth)
            d2 = (await self.client.get("dashboard?force=true&wait=true", headers=self.auth)).json()
            self.assertEqual(d2["storage"]["storage_id"], b["id"])
            self.assertEqual(d2["storage"]["total"], 10000)
            self.assertEqual(d2["storage"]["percent"], 25.0)
            self.assertEqual(d2["connections"]["primary_storage"]["id"], b["id"])

    async def test_subscription_uses_chosen_drive_media_dir_and_baidu_transfer(self):
        b = (await self.client.post("storages", headers=self.auth, json={
            "name": "百度影视盘",
            "driver": "baidu",
            "mount_path": "/百度网盘",
            "movie_dir": "/影视库/电影",
            "tv_dir": "/影视库/电视剧",
            "addition": {"auth_mode": "cookie", "cookie": "BDUSS=b1; STOKEN=s1"},
        })).json()["item"]

        sub_resp = await self.client.post("media/subscribe", headers=self.auth, json={
            "title": "沙丘2",
            "year": "2024",
            "media_type": "movie",
            "storage_id": b["id"],
        })
        self.assertEqual(sub_resp.status_code, 200)
        self.assertEqual(sub_resp.json()["storage_id"], b["id"])

        subs = (await self.client.get("subscribe", headers=self.auth)).json()["items"]
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["storage_id"], b["id"])
        self.assertEqual(subs[0]["storage_name"], "百度影视盘")
        self.assertEqual(subs[0]["save_dir"], "/影视库/电影/沙丘2 (2024)")
        self.assertEqual(subs[0]["full_save_dir"], "/百度网盘/影视库/电影/沙丘2 (2024)")

        # Run the Baidu subscription end-to-end with mocked PanSou + Baidu share APIs
        transfer_calls = []

        def upstream(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            path = request.url.path
            if host == "pan.baidu.com" and path == "/api/list":
                if transfer_calls:
                    return httpx.Response(200, json={
                        "errno": 0,
                        "list": [{"fs_id": 99, "server_filename": "沙丘2 (2024) 4K.mkv", "isdir": 0, "size": 5_000_000_000}],
                    })
                return httpx.Response(200, json={"errno": 0, "list": []})
            if host == "pan.baidu.com" and path == "/share/verify":
                return httpx.Response(200, json={"errno": 0, "randsk": "rand-token"})
            if host == "pan.baidu.com" and path == "/share/list":
                self.assertIn("BDCLND=rand-token", request.headers["cookie"])
                return httpx.Response(200, json={
                    "errno": 0, "share_id": "12345", "uk": "67890",
                    "list": [{"fs_id": 777, "server_filename": "沙丘2 (2024) 4K.mkv", "isdir": 0, "size": 5_000_000_000}],
                })
            if host == "pan.baidu.com" and path == "/api/gettemplatevariable":
                return httpx.Response(200, json={"errno": 0, "result": {"bdstoken": "bds-tok"}})
            if host == "pan.baidu.com" and path == "/api/create":
                return httpx.Response(200, json={"errno": 0})
            if host == "pan.baidu.com" and path == "/share/transfer":
                transfer_calls.append(request.content.decode())
                return httpx.Response(200, json={"errno": 0})
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        job = main.core.claim_subscribe()
        fake_pansou = AsyncMock(return_value={
            "total": 1,
            "merged_by_type": {
                "baidu": [{
                    "url": "https://pan.baidu.com/s/1AbCdEfG?pwd=1234",
                    "password": "1234",
                    "title": "沙丘2 2024 4K HDR",
                }],
            },
        })
        with (
            patch.object(main.TMDB, "search_multi", new_callable=AsyncMock, return_value=[]),
            patch.object(main.PANSOU, "search", fake_pansou),
            patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream),
        ):
            await main.run_claimed_subscription(job)

        self.assertEqual(len(transfer_calls), 1)
        updated = (await self.client.get("subscribe", headers=self.auth)).json()["items"][0]
        self.assertEqual(updated["transfer_status"], "success")
        self.assertEqual(updated["best_title"], "沙丘2 2024 4K HDR")

    async def test_manual_transfer_supports_aliyun_share_links(self):
        a = (await self.client.post("storages", headers=self.auth, json={
            "name": "阿里云盘",
            "driver": "aliyun",
            "mount_path": "/阿里云盘",
            "movie_dir": "/电影",
            "tv_dir": "/电视剧",
            "addition": {"auth_mode": "web_token", "access_token": "ali-tok", "drive_type": "resource", "root_folder_id": "root"},
        })).json()["item"]

        batch_seen = []

        def upstream(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/v2/share_link/get_share_token":
                return httpx.Response(200, json={"share_token": "st-ali"})
            if path == "/adrive/v2/file/list_by_share":
                return httpx.Response(200, json={"items": [{"file_id": "sf1", "name": "Movie.mkv", "type": "file"}]})
            if path == "/v2/user/get":
                return httpx.Response(200, json={"resource_drive_id": "drv-1"})
            if path == "/adrive/v3/file/list":
                return httpx.Response(200, json={"items": [], "next_marker": ""})
            if path == "/adrive/v2/file/createWithFolders":
                body = json.loads(request.content)
                return httpx.Response(200, json={"file_id": f"dir-{body['name']}"})
            if path == "/adrive/v2/batch":
                batch_seen.append(json.loads(request.content))
                return httpx.Response(200, json={"responses": [{"id": "0", "status": 201, "body": {}}]})
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            resp = await self.client.post("transfer", headers=self.auth, json={
                "url": "https://www.alipan.com/s/TestShareId123",
                "pwd": "abcd",
                "title": "测试阿里电影",
                "save_dir": "/影视/_待整理",
                "storage_id": a["id"],
            })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(len(batch_seen), 1)
        self.assertEqual(batch_seen[0]["requests"][0]["body"]["to_drive_id"], "drv-1")


if __name__ == "__main__":
    unittest.main()
