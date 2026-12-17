import hashlib
import hmac
import importlib
import sqlite3
import time
import unittest
from unittest.mock import patch

import httpx


original_connect = sqlite3.connect
with patch.object(sqlite3, "connect", side_effect=lambda _, **kw: original_connect(":memory:", **kw)):
    main = importlib.import_module("app.main")


class UserManagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        main.core.set_setting("secret", "test-user-mgmt-secret")
        main.core.set_setting("api_key", "")
        with main.core._lock, main.core._conn:
            main.core._conn.execute("DELETE FROM users")
        main.core.set_setting("admin_user", "admin")
        main.core.set_setting("admin_pass", "cloudpilot")
        main.core.ensure_initial_admin()

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test/api/v1/",
        )
        self.addAsyncCleanup(self.client.aclose)

    async def _login(self, username: str, password: str) -> httpx.Response:
        return await self.client.post("auth/login", json={"username": username, "password": password})

    async def test_initial_admin_login_and_change_password_revokes_old_token(self):
        bad = await self._login("admin", "wrong-pass")
        self.assertEqual(bad.status_code, 401)

        ok = await self._login("admin", "cloudpilot")
        self.assertEqual(ok.status_code, 200)
        body = ok.json()
        self.assertTrue(body["super_user"])
        self.assertEqual(body["role"], "admin")
        old_headers = {"Authorization": f"Bearer {body['access_token']}"}

        # Legacy 3-part token issued before upgrade still works at token_version == 1
        exp = int(time.time()) + 3600
        raw = f"admin:{exp}"
        sig = hmac.new(b"test-user-mgmt-secret", raw.encode(), hashlib.sha256).hexdigest()[:32]
        legacy_headers = {"Authorization": f"Bearer {raw}:{sig}"}
        me_legacy = await self.client.get("auth/me", headers=legacy_headers)
        self.assertEqual(me_legacy.status_code, 200)
        self.assertEqual(me_legacy.json()["username"], "admin")

        # Wrong current password rejected
        wrong_cur = await self.client.post(
            "auth/change-password",
            headers=old_headers,
            json={"current_password": "nope", "new_password": "new-password-123"},
        )
        self.assertEqual(wrong_cur.status_code, 400)

        # Too-short password rejected
        short_pw = await self.client.post(
            "auth/change-password",
            headers=old_headers,
            json={"current_password": "cloudpilot", "new_password": "123"},
        )
        self.assertEqual(short_pw.status_code, 400)

        # Valid change password succeeds and returns fresh token
        changed = await self.client.post(
            "auth/change-password",
            headers=old_headers,
            json={"current_password": "cloudpilot", "new_password": "new-password-123"},
        )
        self.assertEqual(changed.status_code, 200)
        new_headers = {"Authorization": f"Bearer {changed.json()['access_token']}"}

        # Old token and legacy token are immediately revoked
        self.assertEqual((await self.client.get("auth/me", headers=old_headers)).status_code, 401)
        self.assertEqual((await self.client.get("auth/me", headers=legacy_headers)).status_code, 401)
        # New token works
        self.assertEqual((await self.client.get("auth/me", headers=new_headers)).status_code, 200)
        # Old password fails, new password succeeds
        self.assertEqual((await self._login("admin", "cloudpilot")).status_code, 401)
        self.assertEqual((await self._login("admin", "new-password-123")).status_code, 200)

    async def test_profile_rename_reissues_token(self):
        login = await self._login("admin", "cloudpilot")
        old_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        resp = await self.client.put(
            "auth/profile",
            headers=old_headers,
            json={"username": "chief_admin", "display_name": "站长"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("access_token", data)
        self.assertEqual(data["user"]["username"], "chief_admin")
        self.assertEqual(data["user"]["display_name"], "站长")

        # Old token invalidated, new token active
        self.assertEqual((await self.client.get("auth/me", headers=old_headers)).status_code, 401)
        new_headers = {"Authorization": f"Bearer {data['access_token']}"}
        me = await self.client.get("auth/me", headers=new_headers)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["username"], "chief_admin")

    async def test_admin_crud_rbac_and_safety_guards(self):
        admin_login = await self._login("admin", "cloudpilot")
        admin_id = admin_login.json()["user_id"]
        admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

        # Cannot disable, demote, or delete the sole admin / self
        self.assertEqual(
            (await self.client.put(f"users/{admin_id}", headers=admin_headers, json={"enabled": False})).status_code,
            400,
        )
        self.assertEqual(
            (await self.client.put(f"users/{admin_id}", headers=admin_headers, json={"role": "user"})).status_code,
            400,
        )
        self.assertEqual(
            (await self.client.delete(f"users/{admin_id}", headers=admin_headers)).status_code,
            400,
        )

        # Create regular user
        created = await self.client.post(
            "users",
            headers=admin_headers,
            json={"username": "alice", "password": "alice-password", "display_name": "爱丽丝", "role": "user"},
        )
        self.assertEqual(created.status_code, 200)
        alice = created.json()["item"]
        self.assertEqual(alice["role"], "user")
        self.assertFalse(alice["super_user"])
        self.assertNotIn("password_hash", alice)

        # Case-insensitive duplicate username rejected
        dup = await self.client.post(
            "users",
            headers=admin_headers,
            json={"username": "Alice", "password": "another-password"},
        )
        self.assertEqual(dup.status_code, 400)

        # Regular user login & RBAC enforcement
        alice_login = await self._login("alice", "alice-password")
        self.assertEqual(alice_login.status_code, 200)
        alice_headers = {"Authorization": f"Bearer {alice_login.json()['access_token']}"}

        self.assertEqual((await self.client.get("auth/me", headers=alice_headers)).status_code, 200)
        self.assertEqual((await self.client.get("storages", headers=alice_headers)).status_code, 200)
        self.assertEqual((await self.client.get("users", headers=alice_headers)).status_code, 403)
        self.assertEqual((await self.client.get("settings", headers=alice_headers)).status_code, 403)
        self.assertEqual((await self.client.put("settings", headers=alice_headers, json={"tv_rename": "x"})).status_code, 403)
        self.assertEqual((await self.client.get("settings/test/pansou", headers=alice_headers)).status_code, 403)
        self.assertEqual((await self.client.post("settings/test/pansou", headers=alice_headers, json={})).status_code, 403)
        self.assertEqual((await self.client.get("settings/ai", headers=alice_headers)).status_code, 403)

        # Admin disables alice -> token revoked & login blocked with 403
        dis = await self.client.put(f"users/{alice['id']}", headers=admin_headers, json={"enabled": False})
        self.assertEqual(dis.status_code, 200)
        self.assertEqual((await self.client.get("auth/me", headers=alice_headers)).status_code, 401)
        blocked_login = await self._login("alice", "alice-password")
        self.assertEqual(blocked_login.status_code, 403)

        # Re-enable and reset password
        await self.client.put(f"users/{alice['id']}", headers=admin_headers, json={"enabled": True})
        alice_login2 = await self._login("alice", "alice-password")
        self.assertEqual(alice_login2.status_code, 200)
        alice_headers2 = {"Authorization": f"Bearer {alice_login2.json()['access_token']}"}

        reset = await self.client.post(
            f"users/{alice['id']}/reset-password",
            headers=admin_headers,
            json={"new_password": "alice-new-password"},
        )
        self.assertEqual(reset.status_code, 200)
        self.assertEqual((await self.client.get("auth/me", headers=alice_headers2)).status_code, 401)

        alice_login3 = await self._login("alice", "alice-new-password")
        self.assertEqual(alice_login3.status_code, 200)
        alice_headers3 = {"Authorization": f"Bearer {alice_login3.json()['access_token']}"}

        # Force revoke sessions
        rev = await self.client.post(f"users/{alice['id']}/revoke-sessions", headers=admin_headers)
        self.assertEqual(rev.status_code, 200)
        self.assertFalse(rev.json()["self_revoked"])
        self.assertEqual((await self.client.get("auth/me", headers=alice_headers3)).status_code, 401)

        # Delete alice
        deleted = await self.client.delete(f"users/{alice['id']}", headers=admin_headers)
        self.assertEqual(deleted.status_code, 200)
        users_list = (await self.client.get("users", headers=admin_headers)).json()["items"]
        self.assertEqual(len(users_list), 1)

    async def test_existing_token_backfills_last_login(self):
        # Migrated admin starts with last_login=0 until verified with an existing token
        admin = main.core.get_user_by_username("admin")
        self.assertEqual(admin["last_login"], 0)

        exp = int(time.time()) + 6 * 86400
        raw = f"admin:{exp}"
        sig = hmac.new(b"test-user-mgmt-secret", raw.encode(), hashlib.sha256).hexdigest()[:32]
        legacy_headers = {"Authorization": f"Bearer {raw}:{sig}"}

        me = await self.client.get("auth/me", headers=legacy_headers)
        self.assertEqual(me.status_code, 200)
        self.assertGreater(me.json()["last_login"], 0)
        self.assertAlmostEqual(me.json()["last_login"], exp - 7 * 86400, delta=5)

    async def test_spa_rejects_path_traversal(self):
        if not main.DIST.exists():
            self.skipTest("web/dist not built")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://test/",
        ) as raw_client:
            resp = await raw_client.get("/%2e%2e/%2e%2e/requirements.txt")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/html", resp.headers.get("content-type", ""))
        self.assertNotIn("fastapi==", resp.text)


if __name__ == "__main__":
    unittest.main()
