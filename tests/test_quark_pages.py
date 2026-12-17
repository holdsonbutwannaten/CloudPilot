import asyncio
import importlib.util
import json
import sys
import unittest
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

import app


def load_quark():
    # Load a separate client module so the SQLite-backed app.core stays untouched.
    path = Path(__file__).resolve().parents[1] / "app" / "clients.py"
    spec = importlib.util.spec_from_file_location("app._quark_pages_clients", path)
    clients = importlib.util.module_from_spec(spec)
    core = SimpleNamespace(quark_cookie=lambda: "quark=mock")
    with patch.object(app, "core", core, create=True), patch.dict(sys.modules, {spec.name: clients}):
        spec.loader.exec_module(clients)
    return clients.Quark


Quark = load_quark()


def list_page(items, **metadata):
    return {"status": 200, "code": 0, "data": {"list": items}, "metadata": metadata}


class QuarkClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.quark = Quark()
        self.requests = []
        self.responses = []
        transport = httpx.MockTransport(self.respond)
        self.enterContext(patch.object(
            httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport)
        ))

    def respond(self, request):
        index = len(self.requests)
        self.requests.append(request)
        self.assertLess(index, len(self.responses), f"Unexpected request to {request.url.path}")
        return httpx.Response(200, json=self.responses[index])

    def query_values(self, key):
        return [request.url.params[key] for request in self.requests]

    async def test_ls_uses_total_to_find_second_page_target(self):
        first = {"fid": "first", "file_name": "Intro.mkv"}
        target = {"fid": "target", "file_name": "Target.mkv"}
        last = {"fid": "last", "file_name": "Credits.mkv"}
        self.responses = [
            list_page([first], _total="3"),
            list_page([target]),
            list_page([last]),
        ]

        self.assertEqual(await self.quark.ls("folder&2"), [first, target, last])
        self.assertEqual(self.query_values("_page"), ["1", "2", "3"])
        self.assertEqual(self.query_values("pdir_fid"), ["folder&2"] * 3)
        self.assertEqual(self.query_values("_fetch_total"), ["1"] * 3)
        self.assertEqual(
            {request.url.path for request in self.requests}, {"/1/clouddrive/file/sort"}
        )

    async def test_share_detail_uses_size_cap_and_keeps_token_on_each_page(self):
        first = {"fid": "first", "share_fid_token": "first-token"}
        second = {"fid": "second", "share_fid_token": "second-token"}
        target = {"fid": "target", "share_fid_token": "target-token"}
        self.responses = [list_page([first, second], _size="2"), list_page([target])]
        token = "shared+token/with=padding"

        self.assertEqual(await self.quark.share_detail("share-id", token), [first, second, target])
        self.assertEqual(self.query_values("_page"), ["1", "2"])
        self.assertEqual(self.query_values("_size")[1], "2")
        self.assertEqual(self.query_values("stoken"), [token, token])
        self.assertEqual(self.query_values("pwd_id"), ["share-id", "share-id"])
        self.assertEqual(self.query_values("pdir_fid"), ["0", "0"])
        self.assertEqual(
            {request.url.path for request in self.requests},
            {"/1/clouddrive/share/sharepage/detail"},
        )

    async def test_listing_stops_at_a_repeated_page(self):
        first = {"fid": "first", "file_name": "Intro.mkv"}
        second = {"fid": "second", "file_name": "Act I.mkv"}
        third = {"fid": "third", "file_name": "Act II.mkv"}
        self.responses = [
            list_page([first, second], _total=20),
            list_page([third]),
            list_page([second, {**first, "file_name": "Renamed intro.mkv"}], _total=20),
        ]

        self.assertEqual(await self.quark.ls(), [first, second, third])
        self.assertEqual(self.query_values("_page"), ["1", "2", "3"])

    async def test_listing_stops_at_an_empty_page_even_if_total_is_higher(self):
        item = {"fid": "first"}
        self.responses = [list_page([item], _total=20), list_page([], _total=20)]

        self.assertEqual(await self.quark.ls(), [item])
        self.assertEqual(self.query_values("_page"), ["1", "2"])

    async def test_first_empty_page_with_positive_total_is_unverified(self):
        from fastapi import HTTPException
        self.responses = [list_page([], _total=1)]
        with self.assertRaises(HTTPException):
            await self.quark.ls()

    async def test_task_info_returns_full_task_data(self):
        task_info = getattr(self.quark, "task_info", None)
        self.assertTrue(callable(task_info), "Quark.task_info is missing")
        data = {"status": 2, "save_as": {"save_as_top_fids": ["saved-fid"]}}
        self.responses = [{"status": 200, "code": 0, "data": data}]

        self.assertEqual(await task_info("task+id/1="), data)
        request, = self.requests
        self.assertEqual((request.method, request.url.path), ("GET", "/1/clouddrive/task"))
        self.assertEqual(self.query_values("task_id"), ["task+id/1="])
        self.assertEqual(self.query_values("retry_index"), ["0"])

    async def test_rename_posts_quark_file_id_and_name(self):
        rename = getattr(self.quark, "rename", None)
        self.assertTrue(callable(rename), "Quark.rename is missing")
        self.responses = [{"status": 200, "code": 0, "data": {"fid": "staged"}}]

        self.assertIsNone(await rename("staged", "新名称 & final.mkv"))
        request, = self.requests
        self.assertEqual((request.method, request.url.path), ("POST", "/1/clouddrive/file/rename"))
        self.assertEqual(json.loads(request.content), {"fid": "staged", "file_name": "新名称 & final.mkv"})

    async def test_wait_task_returns_true_after_pending_task_succeeds(self):
        self.responses = [{"data": {"status": 1}}, {"data": {"status": 2}}]

        with patch.object(asyncio, "sleep", new_callable=AsyncMock):
            self.assertIs(await self.quark.wait_task("task-id", timeout=2), True)
        self.assertEqual(self.query_values("retry_index"), ["0", "0"])

    async def test_wait_task_returns_false_when_pending_past_timeout(self):
        self.responses = [{"data": {"status": 1}}]

        with patch.object(asyncio, "sleep", new_callable=AsyncMock):
            self.assertIs(await self.quark.wait_task("task-id", timeout=1), False)
        self.assertEqual(len(self.requests), 1)

    async def test_wait_task_raises_for_failed_task(self):
        self.responses = [{"data": {"status": 3, "message": "mock transfer failure"}}]

        with patch.object(asyncio, "sleep", new_callable=AsyncMock):
            with self.assertRaises(HTTPException) as error:
                await self.quark.wait_task("task-id", timeout=1)
        self.assertEqual(error.exception.status_code, 502)
        self.assertIn("mock transfer failure", error.exception.detail)
