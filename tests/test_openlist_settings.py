import importlib
import json
import sqlite3
import unittest
from unittest.mock import patch

import httpx


original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class OpenListSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request",
            side_effect=AssertionError("Unexpected external request during settings test"),
        ))
        main.core.set_setting("secret", "test-signing-key")
        main.core.set_setting("openlist_url", "http://192.168.0.1:5244")
        main.core.set_setting("openlist_user", "admin")
        main.core.set_setting("openlist_pass", "old-pass")
        main.core.set_setting("library_root", "/Quake/影视")
        main.OL.reset()
        self.auth = {"Authorization": f"Bearer {main.issue_token('admin')}"}
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test/api/v1/",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def test_post_openlist_uses_unsaved_credentials_without_mutating_db(self):
        seen = []

        def upstream(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, str(request.url), json.loads(request.content.decode())))
            if request.url.path == "/api/auth/login":
                body = json.loads(request.content.decode())
                if body == {"username": "admin", "password": "new-pass."}:
                    return httpx.Response(200, json={"code": 200, "data": {"token": "tok-new"}})
                return httpx.Response(200, json={"code": 401, "message": "Invalid username or password"})
            if request.url.path == "/api/fs/list":
                self.assertEqual(request.headers["authorization"], "tok-new")
                return httpx.Response(200, json={
                    "code": 200,
                    "data": {"content": [{"name": "QuarkTV", "is_dir": True}]},
                })
            raise AssertionError(f"Unexpected path: {request.url}")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            resp = await self.client.post("settings/test/openlist", headers=self.auth, json={
                "openlist_url": " http://192.168.77.1:5244/ ",
                "openlist_user": "admin",
                "openlist_pass": "new-pass.",
            })

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, "count": 1, "mounts": ["QuarkTV"]})
        self.assertEqual(seen[0][1], "http://192.168.77.1:5244/api/auth/login")
        # Saved DB settings remain untouched until PUT /settings.
        self.assertEqual(main.core.get_setting("openlist_url"), "http://192.168.0.1:5244")
        self.assertEqual(main.core.get_setting("openlist_pass"), "old-pass")

    async def test_post_openlist_reuses_saved_password_when_omitted(self):
        def upstream(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/auth/login":
                body = json.loads(request.content.decode())
                self.assertEqual(body, {"username": "admin", "password": "old-pass"})
                return httpx.Response(200, json={"code": 200, "data": {"token": "tok-old"}})
            if request.url.path == "/api/fs/list":
                return httpx.Response(200, json={"code": 200, "data": {"content": []}})
            raise AssertionError(f"Unexpected path: {request.url}")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            resp = await self.client.post("settings/test/openlist", headers=self.auth, json={
                "openlist_url": "http://192.168.77.1:5244",
                "openlist_user": "admin",
            })

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, "count": 0, "mounts": []})

    async def test_put_settings_resets_cached_openlist_token_and_trims_url(self):
        main.OL._token = "stale-token"
        resp = await self.client.put("settings", headers=self.auth, json={
            "openlist_url": " http://192.168.77.1:5244 ",
            "openlist_pass": "sample-pass.",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(main.OL._token)
        self.assertEqual(main.core.get_setting("openlist_url"), "http://192.168.77.1:5244")
        self.assertEqual(main.core.get_setting("openlist_pass"), "sample-pass.")

    async def test_openlist_network_timeout_returns_502_not_500(self):
        def timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=timeout):
            resp = await self.client.post("settings/test/openlist", headers=self.auth, json={
                "openlist_url": "http://192.168.77.1:5244",
                "openlist_user": "admin",
                "openlist_pass": "sample-pass.",
            })

        self.assertEqual(resp.status_code, 502)
        self.assertIn("OpenList 连接失败", resp.json()["message"])

    async def test_get_openlist_test_uses_fresh_login_ignoring_stale_token(self):
        main.OL._token = "stale-token"

        def upstream(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/auth/login":
                return httpx.Response(200, json={"code": 401, "message": "Invalid username or password"})
            raise AssertionError(f"Should not call {request.url} with stale token")

        with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", side_effect=upstream):
            resp = await self.client.get("settings/test/openlist", headers=self.auth)

        self.assertEqual(resp.status_code, 502)
        self.assertIn("Invalid username or password", resp.json()["message"])

    def test_strip_openlist_mount_respects_configured_library_root(self):
        main.core.set_setting("library_root", "/QuarkTV/影视")
        self.assertEqual(main.strip_openlist_mount("/QuarkTV/影视/电影"), "/影视/电影")
        self.assertEqual(main.strip_openlist_mount("/Quake/影视/电影"), "/影视/电影")
        self.assertEqual(main.strip_openlist_mount("/影视/电影"), "/影视/电影")
        self.assertEqual(main.strip_openlist_mount("/QuarkTV2/影视"), "/QuarkTV2/影视")
