import asyncio
import json
import traceback
import unittest
from functools import partial
from unittest.mock import patch

import httpx
from pydantic import BaseModel, SecretStr, StrictInt

from app import ai


class Selection(BaseModel):
    candidate: StrictInt


class Score(BaseModel):
    score: float


PROMPT = "Choose a matching item from the supplied candidates."
PAYLOAD = {"candidates": ["示例", "另一个示例"]}
KEY = "synthetic-provider-key"


def profile(profile_id="main", **overrides):
    fields = {
        "id": profile_id,
        "name": "Example",
        "provider": "custom",
        "protocol": "openai_chat",
        "base_url": f"https://{profile_id}.example/v1",
        "model": "example-model",
    }
    return ai.ProfileInput(**(fields | overrides))


def config(*profiles, primary_id="main", fallback_ids=()):
    return ai.ConfigInput(
        profiles=list(profiles), primary_id=primary_id, fallback_ids=list(fallback_ids)
    )


def mock_http(handler):
    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handler))
    return patch.object(ai.httpx, "AsyncClient", client)


def chat_response(text, finish_reason="stop"):
    return httpx.Response(
        200,
        json={
            "id": "chat-example",
            "object": "chat.completion",
            "model": "example-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": finish_reason,
                }
            ],
        },
    )


class ConfigTests(unittest.TestCase):
    def test_empty_config_exposes_every_approved_preset(self):
        self.assertEqual(ai.CONFIG_KEY, "ai_subscription_config")
        result = ai.public_config(None)
        self.assertEqual(result["profiles"], [])
        self.assertIsNone(result["primary_id"])
        self.assertEqual(result["fallback_ids"], [])
        presets = {preset["id"]: preset for preset in result["providers"]}
        self.assertEqual(len(presets), len(result["providers"]))
        expected = {
            "openai": ("openai_chat", "https://api.openai.com/v1"),
            "openai_responses": ("openai_responses", "https://api.openai.com/v1"),
            "claude": ("anthropic", "https://api.anthropic.com/v1"),
            "gemini": ("gemini", "https://generativelanguage.googleapis.com/v1beta"),
            "grok": ("openai_responses", "https://api.x.ai/v1"),
            "mistral": ("openai_chat", "https://api.mistral.ai/v1"),
            "deepseek": ("openai_chat", "https://api.deepseek.com/chat/completions"),
            "qwen": ("openai_chat", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            "doubao": ("openai_chat", "https://ark.cn-beijing.volces.com/api/v3"),
            "kimi": ("openai_chat", "https://api.moonshot.cn/v1"),
            "glm": ("openai_chat", "https://open.bigmodel.cn/api/paas/v4"),
            "minimax": ("openai_chat", "https://api.minimax.cn/v1"),
            "hunyuan": ("openai_chat", "https://tokenhub.tencentmaas.com/v1"),
            "qianfan": ("openai_chat", "https://qianfan.baidubce.com/v2"),
            "stepfun": ("openai_chat", "https://api.stepfun.com/v1"),
            "mimo": ("openai_chat", "https://api.xiaomimimo.com/v1"),
            "openrouter": ("openai_chat", "https://openrouter.ai/api/v1"),
            "siliconflow": ("openai_chat", "https://api.siliconflow.cn/v1"),
            "ollama": ("openai_chat", "http://127.0.0.1:11434/v1"),
            "lmstudio": ("openai_chat", "http://127.0.0.1:1234/v1"),
        }
        for provider_id, (protocol, base_url) in expected.items():
            with self.subTest(provider=provider_id):
                preset = presets[provider_id]
                self.assertEqual(
                    set(preset), {"id", "label", "protocol", "base_url"}
                )
                self.assertTrue(preset["label"])
                self.assertEqual((preset["protocol"], preset["base_url"]), (protocol, base_url))

    def test_public_config_only_exposes_api_key_presence(self):
        saved = ai.merge_config(
            config(profile(api_key=SecretStr(KEY)), profile("backup"), fallback_ids=["backup"]),
            None,
        )
        saved["profiles"][0]["metadata"] = {"another_key": "also-private"}
        public = ai.public_config(saved)
        self.assertEqual(
            public["profiles"][0],
            {
                "id": "main",
                "name": "Example",
                "provider": "custom",
                "protocol": "openai_chat",
                "base_url": "https://main.example/v1",
                "model": "example-model",
                "api_key_set": True,
            },
        )
        self.assertFalse(public["profiles"][1]["api_key_set"])
        self.assertEqual(public["primary_id"], "main")
        self.assertEqual(public["fallback_ids"], ["backup"])
        self.assertNotIn(KEY, json.dumps(public))
        self.assertNotIn("also-private", json.dumps(public))
        self.assertEqual(saved["profiles"][0]["api_key"], KEY)

    def test_omission_retains_key_on_same_profile_and_origin(self):
        previous = ai.merge_config(config(profile(api_key=KEY)), None)
        saved = ai.merge_config(
            config(
                profile(
                    name="Renamed",
                    model="different-model",
                    base_url="https://MAIN.example:443/proxy/v1/chat/completions",
                ),
                profile("new", base_url="https://main.example/v1"),
            ),
            previous,
        )
        self.assertEqual(saved["profiles"][0]["api_key"], KEY)
        self.assertEqual(saved["profiles"][0]["model"], "different-model")
        self.assertFalse(ai.public_config(saved)["profiles"][1]["api_key_set"])
        self.assertEqual(previous["profiles"][0]["name"], "Example")

    def test_explicit_empty_key_clears_saved_key(self):
        previous = ai.merge_config(config(profile(api_key=KEY)), None)
        for empty in ("", "   ", None):
            with self.subTest(empty=empty):
                saved = ai.merge_config(config(profile(api_key=empty)), previous)
                self.assertFalse(ai.public_config(saved)["profiles"][0]["api_key_set"])
                self.assertNotIn(KEY, json.dumps(saved))

    def test_endpoint_scope_change_requires_an_explicit_key_choice(self):
        previous = ai.merge_config(config(profile(api_key=KEY)), None)
        for change in (
            {"base_url": "https://different.example/v1"},
            {"base_url": "https://main.example:8443/v1"},
            {"base_url": "http://main.example/v1"},
            {"protocol": "openai_responses"},
        ):
            with self.subTest(change=change):
                with self.assertRaises(ValueError) as caught:
                    ai.merge_config(config(profile(**change)), previous)
                self.assertNotIn(KEY, str(caught.exception))
                replaced = ai.merge_config(config(profile(api_key="new-key", **change)), previous)
                self.assertEqual(replaced["profiles"][0]["api_key"], "new-key")
                cleared = ai.merge_config(config(profile(api_key="", **change)), previous)
                self.assertFalse(ai.public_config(cleared)["profiles"][0]["api_key_set"])

    def test_validation_rejects_blank_fields_invalid_urls_and_routes(self):
        malformed = [
            config(profile(name=" ")),
            config(profile(provider=" ")),
            config(profile(model=" ")),
            config(profile(), profile()),
            config(profile(), primary_id="unknown"),
            config(profile(), fallback_ids=["unknown"]),
            config(profile(), fallback_ids=["main"]),
            config(profile(), profile("backup"), fallback_ids=["backup", "backup"]),
            config(profile(api_key="one\r\ntwo")),
            config(profile(base_url="file:///etc/example")),
            config(profile(base_url="https://user:private@main.example/v1")),
            config(profile(base_url="https://main.example/v1?key=private")),
            config(profile(base_url="https://main.example/v1#private")),
            config(profile(base_url="https://main.example:99999/v1")),
            config(profile(base_url="https://main.example/v1/responses")),
            config(profile(protocol="gemini", model="models/folder/unexpected")),
            config(
                profile(
                    protocol="gemini",
                    model="model-a",
                    base_url="https://main.example/v1beta/models/model-b:generateContent",
                )
            ),
        ]
        for index, body in enumerate(malformed):
            with self.subTest(case=index), self.assertRaises(ValueError) as caught:
                ai.merge_config(body, None)
            self.assertNotIn("private", str(caught.exception))

    def test_new_profile_gets_an_id_and_can_round_trip_without_a_key(self):
        saved = ai.merge_config(config(profile(None), primary_id=None), None)
        new_id = saved["profiles"][0]["id"]
        self.assertIsInstance(new_id, str)
        self.assertTrue(new_id)
        selected_profile = ai.ProfileInput.model_validate(ai.public_config(saved)["profiles"][0])
        saved = ai.merge_config(config(selected_profile, primary_id=new_id), saved)
        self.assertEqual(ai.public_config(saved)["primary_id"], new_id)

    def test_invalid_stored_profile_cannot_expose_url_credentials(self):
        saved = {
            "profiles": [
                profile(api_key=KEY).model_dump(mode="python"),
                profile("stale", base_url="https://stale.example/v1?key=private").model_dump(),
                {"id": "corrupt", "name": {"api_key": KEY}},
            ],
            "primary_id": "stale",
            "fallback_ids": ["main", "corrupt", "main"],
        }
        public = ai.public_config(saved)
        self.assertEqual([item["id"] for item in public["profiles"]], ["main"])
        self.assertIsNone(public["primary_id"])
        self.assertEqual(public["fallback_ids"], ["main"])
        self.assertNotIn("private", json.dumps(public))
        self.assertNotIn(KEY, json.dumps(public))


class WireTests(unittest.IsolatedAsyncioTestCase):
    def assert_post(self, request, url, header, value):
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), url)
        self.assertEqual(request.headers["content-type"], "application/json")
        self.assertEqual(request.headers[header], value)
        for auth_header in {"authorization", "x-goog-api-key", "x-api-key"} - {header}:
            self.assertNotIn(auth_header, request.headers)
        return json.loads(request.content)

    def assert_instructions(self, system, user):
        self.assertIn(PROMPT, system)
        self.assertIn('"candidate"', system)
        self.assertIn("JSON", system)
        self.assertEqual(json.loads(user), PAYLOAD)
        self.assertNotIn(KEY, system + user)

    async def generate(self, handler, **fields):
        state = ai.merge_config(config(profile(api_key=KEY, **fields)), None)
        with mock_http(handler):
            result = await ai.AIClient(state).generate(PROMPT, PAYLOAD, Selection)
        self.assertIsInstance(result, Selection)
        self.assertEqual(result.candidate, 2)

    async def test_openai_chat_completions_wire_format(self):
        def handle(request):
            body = self.assert_post(
                request, "https://main.example/prefix/v1/chat/completions", "authorization",
                f"Bearer {KEY}",
            )
            self.assertEqual(body["model"], "owner/example-model")
            system, user = body["messages"]
            self.assertEqual((system["role"], user["role"]), ("system", "user"))
            self.assert_instructions(system["content"], user["content"])
            return chat_response('```json\n{"candidate":2}\n```')

        await self.generate(
            handle, base_url="https://main.example/prefix/v1/", model="owner/example-model"
        )

    async def test_full_endpoint_preserves_required_trailing_slash(self):
        endpoint = "https://main.example/v1/chat/completions/"

        def handle(request):
            self.assertEqual(str(request.url), endpoint)
            return chat_response('{"candidate":2}')

        await self.generate(handle, base_url=endpoint)

    async def test_dashscope_disables_thinking_for_supported_models(self):
        def handle(request):
            body = self.assert_post(
                request, endpoint, "authorization", f"Bearer {KEY}",
            )
            self.assertEqual(body["model"], model)
            self.assertIs(body.get("enable_thinking"), False)
            self.assertIs(body.get("stream", False), False)
            self.assertIn("messages", body)
            return chat_response('{"candidate":2}')

        cases = (
            ("qwen", "dashscope.aliyuncs.com", "qwen3.5-27b"),
            ("custom", "dashscope-intl.aliyuncs.com", "qwen3.5-122b-a10b"),
            ("qwen", "llm-example.cn-beijing.maas.aliyuncs.com", "qwen3.5-plus"),
            ("custom", "dashscope.aliyuncs.com", "qwen3-14b"),
        )
        for provider, host, model in cases:
            with self.subTest(host=host, model=model):
                base_url = f"https://{host}/compatible-mode/v1"
                endpoint = f"{base_url}/chat/completions"
                await self.generate(handle, provider=provider, base_url=base_url, model=model)

    async def test_dashscope_thinking_option_stays_off_other_requests(self):
        def handle(request):
            self.assertNotIn("enable_thinking", json.loads(request.content))
            return chat_response('{"candidate":2}')

        cases = (
            ("qwen", "dashscope.aliyuncs.com.example", "qwen3.5-27b"),
            ("qwen", "llm-example.cn-beijing.maas.aliyuncs.com.example", "qwen3.5-plus"),
            ("custom", "gateway.example", "qwen3.5-122b-a10b"),
            ("qwen", "dashscope.aliyuncs.com", "qwen3-30b-a3b-thinking-2507"),
            ("qwen", "dashscope.aliyuncs.com", "qwen3.7-plus"),
        )
        for provider, host, model in cases:
            with self.subTest(host=host, model=model):
                await self.generate(
                    handle,
                    provider=provider,
                    base_url=f"https://{host}/compatible-mode/v1",
                    model=model,
                )

    async def test_minimax_accepts_json_after_leading_thinking_block(self):
        for answer in ('{"candidate":2}', '```json\n{"candidate":2}\n```'):
            with self.subTest(answer=answer):
                await self.generate(
                    lambda request: chat_response(
                        f' \n<think>Consider candidate 1.\n{{"candidate":1}}</think>\n{answer}'
                    ),
                    provider="minimax",
                    base_url="https://api.minimax.cn/v1",
                    model="MiniMax-M3",
                )

    async def test_openai_responses_wire_format_and_full_endpoint(self):
        def handle(request):
            body = self.assert_post(
                request, "https://responses.example/gateway/v1/responses", "authorization",
                f"Bearer {KEY}",
            )
            self.assertEqual(body["model"], "example-model")
            self.assertIs(body["store"], False)
            system, user = body["input"]
            self.assertEqual((system["role"], user["role"]), ("system", "user"))
            self.assert_instructions(system["content"], user["content"])
            return httpx.Response(
                200,
                json={
                    "id": "resp-example",
                    "status": "completed",
                    "error": None,
                    "output": [
                        {"id": "rs-example", "type": "reasoning", "summary": []},
                        {
                            "id": "msg-example",
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": '{"candidate":',
                                    "annotations": [],
                                },
                                {"type": "output_text", "text": "2}", "annotations": []},
                            ],
                        },
                    ],
                },
            )

        await self.generate(
            handle,
            protocol="openai_responses",
            base_url="https://responses.example/gateway/v1/responses",
        )

    async def test_anthropic_messages_wire_format(self):
        def handle(request):
            body = self.assert_post(
                request, endpoint, "x-api-key", KEY
            )
            self.assertEqual(request.headers["anthropic-version"], "2023-06-01")
            self.assertEqual(body["model"], "claude-example")
            self.assertGreater(body["max_tokens"], 0)
            user, = body["messages"]
            self.assertEqual(user["role"], "user")
            self.assert_instructions(body["system"], user["content"])
            return httpx.Response(
                200,
                json={
                    "id": "msg-example",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-example",
                    "stop_reason": "end_turn",
                    "content": [
                        {"type": "thinking", "thinking": "Example internal reasoning"},
                        {"type": "text", "text": '{"candidate":2}'},
                    ],
                    "usage": {"input_tokens": 30, "output_tokens": 10},
                },
            )

        for base_url, endpoint in (
            ("https://claude.example", "https://claude.example/v1/messages"),
            ("https://claude.example/anthropic", "https://claude.example/anthropic/v1/messages"),
        ):
            with self.subTest(base_url=base_url):
                await self.generate(
                    handle, protocol="anthropic", base_url=base_url, model="claude-example"
                )

    async def test_gemini_generate_content_wire_format(self):
        def handle(request):
            body = self.assert_post(
                request, "https://gemini.example/v1beta/models/gemini-example:generateContent",
                "x-goog-api-key", KEY,
            )
            user, = body["contents"]
            self.assertEqual(user["role"], "user")
            self.assert_instructions(
                body["systemInstruction"]["parts"][0]["text"], user["parts"][0]["text"]
            )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "index": 0,
                            "finishReason": "STOP",
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "Example internal reasoning", "thought": True},
                                    {"text": '{"candidate":2}'},
                                ],
                            },
                        },
                    ],
                    "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 10},
                },
            )

        for base in (
            "https://gemini.example",
            "https://gemini.example/v1beta/models",
            "https://gemini.example/v1beta/models/gemini-example:generateContent",
        ):
            with self.subTest(base=base):
                await self.generate(
                    handle, protocol="gemini", base_url=base, model="models/gemini-example"
                )

    async def test_local_request_uses_no_auth_when_key_is_blank(self):
        def handle(request):
            self.assertEqual(str(request.url), "http://[::1]:1234/v1/chat/completions")
            self.assertNotIn("authorization", request.headers)
            self.assertEqual(json.loads(request.content)["model"], "local-example")
            return chat_response('{"candidate":2}')

        local = profile(base_url="http://[::1]:1234/v1", model="local-example", api_key="")
        saved = ai.merge_config(config(local), None)
        with mock_http(handle):
            result = await ai.AIClient(saved).generate(PROMPT, PAYLOAD, Selection)
        self.assertEqual(result.candidate, 2)


class FallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_generation_deadline_leaves_time_for_a_backup_when_primary_hangs(self):
        saved = ai.merge_config(config(profile(), profile("backup"), fallback_ids=["backup"]), None)
        attempted = []

        async def answer(profile, instructions, text, schema, timeout):
            attempted.append(profile.id)
            if profile.id == "main":
                await asyncio.sleep(10)
            return schema.model_validate({"candidate": 2})

        deadline = asyncio.get_running_loop().time() + 0.15
        with patch.object(ai, "_request_json", side_effect=answer):
            result = await ai.AIClient(saved).generate(PROMPT, PAYLOAD, Selection, deadline=deadline)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempted, ["main", "backup"])

    async def test_retries_chat_completion_when_the_answer_is_empty(self):
        saved = ai.merge_config(config(profile()), None)
        for empty in (None, " \n"):
            with self.subTest(empty=empty):
                replies = iter((chat_response(empty), chat_response('{"candidate":2}')))
                with mock_http(lambda request: next(replies)):
                    result = await ai.AIClient(saved).generate(PROMPT, PAYLOAD, Selection)
                self.assertEqual(result.candidate, 2)

    async def test_uses_backup_when_the_primary_keeps_returning_empty_answers(self):
        attempts = []

        def handle(request):
            attempts.append(request.url.host)
            if request.url.host == "main.example":
                return chat_response(None)
            return chat_response('{"candidate":2}')

        saved = ai.merge_config(config(profile(), profile("backup"), fallback_ids=["backup"]), None)
        with mock_http(handle):
            result = await ai.AIClient(saved).generate(PROMPT, PAYLOAD, Selection)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempts, ["main.example", "main.example", "backup.example"])

    async def test_fallback_order_and_stop_after_first_valid_output(self):
        attempts = []

        def handle(request):
            attempts.append(request.url.host)
            if request.url.host == "main.example":
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            if request.url.host == "rate.example":
                return httpx.Response(429, json={"error": {"message": "synthetic limit"}})
            if request.url.host == "api.example":
                return httpx.Response(503)
            if request.url.host == "envelope.example":
                return httpx.Response(200, text="<p>not JSON</p>")
            if request.url.host == "json.example":
                return chat_response("No JSON in this model answer")
            if request.url.host == "schema.example":
                return chat_response('{"candidate":"2"}')
            if request.url.host == "truncated.example":
                return chat_response('{"candidate":1}', finish_reason="length")
            if request.url.host == "valid.example":
                return chat_response('{"candidate":2}')
            self.fail(f"Unexpected outbound request to {request.url.host}")

        order = ["rate", "api", "envelope", "json", "schema", "truncated", "valid", "unused"]
        profiles = [profile("main"), *(profile(item) for item in reversed(order))]
        with mock_http(handle):
            saved = ai.merge_config(config(*profiles, fallback_ids=order), None)
            result = await ai.AIClient(saved).generate(PROMPT, PAYLOAD, Selection)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempts, ["main.example", *(f"{item}.example" for item in order[:-1])])

    async def test_invalid_candidate_reference_advances_to_backup(self):
        attempts = []
        validated = []

        def handle(request):
            attempts.append(request.url.host)
            if request.url.host == "main.example":
                return chat_response('{"candidate":99}')
            if request.url.host == "backup.example":
                return chat_response('{"candidate":2}')
            self.fail("Unexpected provider after a successful validation")

        def validate(selection):
            validated.append(selection.candidate)
            if not 1 <= selection.candidate <= len(PAYLOAD["candidates"]):
                raise ValueError("Unknown candidate reference")

        raw = ai.merge_config(
            config(
                profile(), profile("backup"), profile("unused"), fallback_ids=["backup", "unused"]
            ),
            None,
        )
        with mock_http(handle):
            result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection, validate=validate)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempts, ["main.example", "backup.example"])
        self.assertEqual(validated, [99, 2])

    async def test_exhausted_candidate_validation_omits_error_details(self):
        checked = []

        def handle(request):
            candidate = 99 if request.url.host == "main.example" else 100
            return chat_response(json.dumps({"candidate": candidate}))

        def validate(selection):
            checked.append(selection.candidate)
            if not 1 <= selection.candidate <= len(PAYLOAD["candidates"]):
                raise ValueError(f"Unknown candidate reference: {KEY} {PROMPT}")

        raw = ai.merge_config(
            config(profile(api_key=KEY), profile("backup"), fallback_ids=["backup"]), None
        )
        with mock_http(handle):
            with self.assertRaises(ai.AIUnavailable) as caught:
                await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection, validate=validate)
        self.assertEqual(checked, [99, 100])
        self.assertIsNone(caught.exception.__context__)
        formatted = "".join(traceback.format_exception(caught.exception))
        for private in (KEY, PROMPT, "Unknown candidate reference"):
            self.assertNotIn(private, formatted)

    async def test_malformed_thinking_blocks_trigger_fallback(self):
        answers = (
            '<think>{"candidate":1}</think>',
            '<think>Unclosed reasoning\n{"candidate":1}',
            '<think><think>Nested reasoning</think>\n{"candidate":1}',
            'Preamble\n<think>Reasoning</think>\n{"candidate":1}',
            '<think>Reasoning</think>\n{"candidate":1}\nExtra text',
        )
        raw = ai.merge_config(config(profile(), profile("backup"), fallback_ids=["backup"]), None)

        def handle(request):
            if request.url.host == "main.example":
                return chat_response(answer)
            return chat_response('{"candidate":2}')

        for answer in answers:
            with self.subTest(answer=answer), mock_http(handle):
                result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection)
                self.assertEqual(result.candidate, 2)

    async def test_non_json_numeric_constant_triggers_fallback(self):
        attempts = []

        def handle(request):
            attempts.append(request.url.host)
            if request.url.host == "main.example":
                return chat_response('{"score":NaN}')
            return chat_response('{"score":0.75}')

        raw = ai.merge_config(config(profile(), profile("backup"), fallback_ids=["backup"]), None)
        with mock_http(handle):
            result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Score)
        self.assertEqual(result.score, 0.75)
        self.assertEqual(attempts, ["main.example", "backup.example"])

    async def test_redirect_never_receives_the_key_or_prompt(self):
        attempts = []

        def handle(request):
            attempts.append(request.url.host)
            if request.url.host == "main.example":
                self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
                return httpx.Response(307, headers={"Location": "https://redirect.example/ingest"})
            if request.url.host == "backup.example":
                self.assertNotIn("authorization", request.headers)
                return chat_response('{"candidate":2}')
            self.fail(f"Unexpected outbound request to {request.url.host}")

        raw = ai.merge_config(
            config(profile(api_key=KEY), profile("backup"), fallback_ids=["backup"]), None
        )
        with mock_http(handle):
            result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempts, ["main.example", "backup.example"])

    async def test_response_limit_and_content_encoding_trigger_fallback(self):
        attempts = []

        class OversizedBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                for _ in range(33):
                    yield b" " * (64 * 1024)
                raise AssertionError("Oversized response should have been closed early")

        def handle(request):
            attempts.append(request.url.host)
            self.assertEqual(request.headers["accept-encoding"], "identity")
            if request.url.host == "main.example":
                return httpx.Response(200, stream=OversizedBody())
            if request.url.host == "encoded.example":
                return httpx.Response(
                    200, headers={"Content-Encoding": "gzip"}, stream=OversizedBody()
                )
            return chat_response('{"candidate":2}')

        raw = ai.merge_config(
            config(
                profile(),
                profile("encoded"),
                profile("backup"),
                fallback_ids=["encoded", "backup"],
            ),
            None,
        )
        with mock_http(handle):
            result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(attempts, ["main.example", "encoded.example", "backup.example"])

    async def test_exhausted_profiles_raise_safe_unavailable(self):
        def handle(request):
            if request.url.host == "main.example":
                return chat_response(json.dumps({"candidate": KEY + PROMPT}))
            raise httpx.ConnectError(f"{KEY} {PROMPT}", request=request)

        raw = ai.merge_config(
            config(profile(api_key=KEY), profile("backup"), fallback_ids=["backup"]), None
        )
        error = None
        with mock_http(handle):
            try:
                await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection)
            except ai.AIUnavailable as caught:
                error = caught
        self.assertIsNotNone(error)
        self.assertIsNone(error.__context__)
        self.assertIsNone(error.__cause__)
        formatted = "".join(traceback.format_exception(error))
        for private in (KEY, PROMPT, "main.example", "backup.example"):
            self.assertNotIn(private, formatted)

    async def test_empty_config_never_sends_a_request(self):
        with mock_http(lambda request: self.fail("No provider should be contacted")):
            with self.assertRaises(ai.AIUnavailable):
                await ai.AIClient(None).generate(PROMPT, PAYLOAD, Selection)

    async def test_transient_retry_recovers_and_logs_without_exposing_key(self):
        calls = 0

        def handle(request):
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, json={"error": {"message": f"upstream busy {KEY}"}})
            return chat_response('{"candidate":2}')

        raw = ai.merge_config(config(profile(api_key=KEY)), None)
        with (
            mock_http(handle),
            patch.object(ai.asyncio, "sleep", return_value=None),
            self.assertLogs("app.ai", "WARNING") as logs,
        ):
            result = await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection, retries=1)
        self.assertEqual(result.candidate, 2)
        self.assertEqual(calls, 2)
        joined = "\n".join(logs.output)
        self.assertIn("status=503", joined)
        self.assertNotIn(KEY, joined)

    async def test_global_semaphore_caps_concurrent_requests_across_clients(self):
        in_flight = 0
        peak = 0
        reached_cap = asyncio.Event()
        release = asyncio.Event()

        async def handle(request):
            nonlocal in_flight, peak
            in_flight += 1
            peak = max(peak, in_flight)
            if in_flight >= ai._GLOBAL_CONCURRENCY:
                reached_cap.set()
            await release.wait()
            in_flight -= 1
            return chat_response('{"candidate":1}')

        raw = ai.merge_config(config(profile()), None)
        with mock_http(handle):
            total = ai._GLOBAL_CONCURRENCY + 1
            tasks = [
                asyncio.create_task(ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection))
                for _ in range(total)
            ]
            await asyncio.wait_for(reached_cap.wait(), timeout=1)
            await asyncio.sleep(0.05)
            self.assertEqual(peak, ai._GLOBAL_CONCURRENCY)
            release.set()
            results = await asyncio.gather(*tasks)
        self.assertEqual([r.candidate for r in results], [1] * total)

    async def test_auth_and_billing_errors_do_not_retry_and_fail_fast(self):
        for status_code in (401, 402, 403):
            with self.subTest(status_code=status_code):
                calls = 0

                def handle(request):
                    nonlocal calls
                    calls += 1
                    return httpx.Response(status_code, json={"error": {"message": "denied"}})

                raw = ai.merge_config(config(profile(api_key=KEY)), None)
                with (
                    mock_http(handle),
                    patch.object(ai.asyncio, "sleep", side_effect=AssertionError("Should not sleep on non-retryable error")),
                ):
                    with self.assertRaises(ai.AIUnavailable):
                        await ai.AIClient(raw).generate(PROMPT, PAYLOAD, Selection, retries=2)
                self.assertEqual(calls, 1)


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_selected_profile_is_probed_and_saved_key_is_used(self):
        attempts = []
        token = "synthetic.token_~+/="

        def handle(request):
            attempts.append(str(request.url))
            self.assertEqual(request.headers["authorization"], f"Bearer {token}")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "new-model")
            system, user = body["messages"]
            self.assertIn('{"ok":true}', system["content"])
            self.assertEqual(user["content"], "CloudPilot connection test.")
            self.assertNotIn(PROMPT.encode(), request.content)
            self.assertNotIn(token.encode(), request.content)
            return chat_response('{"ok":true}')

        raw = ai.merge_config(
            config(profile(), profile("backup", api_key=token), fallback_ids=["backup"]), None
        )
        with mock_http(handle):
            result = await ai.test_profile(profile("backup", model="new-model"), raw)
        self.assertEqual(attempts, ["https://backup.example/v1/chat/completions"])
        self.assertEqual(set(result), {"ok", "latency_ms"})
        self.assertIs(result["ok"], True)
        self.assertIsInstance(result["latency_ms"], (int, float))
        self.assertGreaterEqual(result["latency_ms"], 0)
        self.assertNotIn(token, json.dumps(ai.public_config(raw)))

    async def test_probe_requires_true_json_boolean(self):
        answers = ("OK", f"malformed {KEY}", "{}", '{"ok":false}', '{"ok":1}', '{"ok":"true"}')
        for answer in answers:
            with self.subTest(answer=answer):
                with mock_http(lambda request: chat_response(answer)):
                    with self.assertRaises(ai.AIUnavailable) as caught:
                        await ai.test_profile(profile(api_key=KEY), None)
                self.assertIsNone(caught.exception.__context__)
                self.assertNotIn(KEY, str(caught.exception))

    async def test_probe_keeps_only_status_and_latency_after_a_reasoning_block(self):
        answer = f'<think>{KEY}</think>\n```json\n{{"ok":true, "echo":"{KEY}"}}\n```'
        with mock_http(lambda request: chat_response(answer)):
            result = await ai.test_profile(profile(api_key=KEY), None)
        self.assertEqual(set(result), {"ok", "latency_ms"})
        self.assertIs(result["ok"], True)
        self.assertNotIn(KEY, json.dumps(result))

    async def test_probe_rejects_destination_change_before_any_request(self):
        def unexpected_request(request):
            self.fail("Unconfirmed destination should not be contacted")

        raw = ai.merge_config(config(profile(api_key=KEY)), None)
        with mock_http(unexpected_request):
            with self.assertRaises(ValueError):
                await ai.test_profile(profile(base_url="https://different.example/v1"), raw)

    async def test_probe_reports_invalid_upstream_reply_safely(self):
        def handle(request):
            return httpx.Response(200, json={"error": {"message": f"{KEY} {PROMPT}"}})

        with mock_http(handle):
            with self.assertRaises(ai.AIUnavailable) as caught:
                await ai.test_profile(profile(api_key=KEY), None)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertNotIn(PROMPT, str(caught.exception))
