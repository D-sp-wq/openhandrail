"""Console HTTP routes against an in-memory repository and a loopback model."""

import base64
import json
import unittest

from handrail.server import ServerThread
from tests.helpers import MockProviderServer, http_request, new_plane


PROVIDER = "openai-compatible"
DOCUMENT = {"title": "项目进度", "text": "进度正常。", "rows": [["模块", "完成"], ["桌面", "80"]]}
REPORT = {"kind": "document", **DOCUMENT}
ELEMENTS = [
    {"id": "b1", "role": "link", "name": "详情"},
    {"id": "b2", "role": "textbox", "name": "筛选"},
    {"id": "b3", "role": "button", "name": "下一页"},
]
TURNS = [
    {"role": "user", "text": "请帮我拟一个标题"},
    {"role": "assistant", "text": "项目进度"},
    {"role": "user", "text": "改成周报标题"},
]


class WorkbenchHttpTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.server = ServerThread(self.plane).start()
        self.addCleanup(self.server.stop)
        self.output = REPORT
        self.model = self.enterContext(MockProviderServer(self.respond))
        self.config = self.plane.configure_provider(PROVIDER, model="fixture", base_url=self.model.base_url)["config"]
        self.destination = {"provider_id": PROVIDER, "revision": self.config["revision"]}
        self.request = {**self.destination, "goal": "整理项目表格", "confirm": True, "source": DOCUMENT}
        self.browser = {**self.request, "browser": True, "elements": ELEMENTS, "progress": ["查看首页"]}
        self.dialogue = {**self.destination, "turns": TURNS}

    def respond(self, request):
        content = self.output if isinstance(self.output, str) else json.dumps(self.output, ensure_ascii=False)
        payload = {"choices": [{"message": {"content": content}}]}
        return 200, {"Content-Type": "application/json"}, json.dumps(payload).encode()

    def post(self, route, data, expected=200, **kwargs):
        status, headers, payload = http_request(self.server.port, "POST", "/api/v1/" + route, body=data, **kwargs)
        self.assertEqual(status, expected, payload)
        self.assertEqual(headers["cache-control"], "no-store")
        return payload

    def model_input(self):
        request = self.model.requests[-1]
        self.assertEqual(request["path"], "/chat/completions")
        self.assertEqual(request["body"]["model"], "fixture")
        messages = request["body"]["messages"]
        self.assertEqual([item["role"] for item in messages], ["system", "user"])
        return json.loads(messages[1]["content"])

    def test_model_report_round_trips_through_both_static_office_formats(self):
        source = dict(DOCUMENT, path="private-path", data="raw-file")
        report = self.post("workbench/plan", dict(self.request, source=source, elements=ELEMENTS))
        self.assertEqual(report, REPORT)
        self.assertEqual(self.model_input(), {"source": DOCUMENT, "goal": self.request["goal"]})
        for kind in ("docx", "xlsx"):
            with self.subTest(kind=kind):
                package = self.post("office/write", dict(report, kind=kind))
                self.assertTrue(base64.b64decode(package["data"], validate=True).startswith(b"PK"))
                read = self.post("office/read", dict(package, filename="输出." + kind))
                self.assertEqual(read, dict(DOCUMENT, truncated=False))
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.plane.list_tasks(), [])

    def test_browser_can_only_propose_actions_for_supplied_targets(self):
        elements = [dict(item, value="private", href="https://test.invalid/?secret") for item in ELEMENTS]
        for proposal in ({"kind": "click", "id": "b1"}, {"kind": "click", "id": "b3"},
                         {"kind": "fill", "id": "b2", "text": "项目"}, {"kind": "scroll", "direction": "down"}):
            with self.subTest(proposal=proposal):
                self.output = proposal
                result = self.post("workbench/plan", dict(self.browser, elements=elements))
                self.assertEqual(result, proposal)
                self.assertEqual(self.model_input(), {"goal": self.request["goal"], "source": DOCUMENT,
                                                       "elements": ELEMENTS, "previous": ["查看首页"]})
        self.assertEqual(self.plane.list_tasks(), [])

    def test_model_cannot_choose_another_target_or_inject_commands(self):
        for proposal in (
            {"kind": "click", "id": "b99"},
            {"kind": "click", "id": "b2"},
            {"kind": "click", "id": "b3", "approved": True},
            {"kind": "fill", "id": "b1", "text": "wrong-role"},
            {"kind": "fill", "id": "b2", "text": "line one\nline two"},
            {"kind": "fill", "id": "b2", "text": "x" * 501},
            {"kind": "fill", "id": "b2", "text": 100},
            {"kind": "scroll", "direction": "right"},
            {"kind": "open", "url": "https://test.invalid/"},
            {"kind": "approve_once"},
            dict(REPORT, action={"type": "open_app", "app": "notepad"}),
            dict(REPORT, rows=[[{"formula": "=1+1"}]]),
            dict(REPORT, title="x" * 121),
            "malformed response with private text",
        ):
            with self.subTest(proposal=proposal):
                self.output = proposal
                result = self.post("workbench/plan", self.browser, 502)
                self.assertEqual(result["error"]["code"], "INVALID_MODEL_RESULT")
                self.assertNotIn("private text", str(result))
        self.assertEqual(self.plane.list_tasks(), [])

    def test_document_only_and_eighth_completed_browser_step_allow_only_a_report(self):
        for body in (self.request, dict(self.browser, progress=["滚动"] * 8)):
            with self.subTest(browser=body.get("browser")):
                self.output = {"kind": "scroll", "direction": "down"}
                self.post("workbench/plan", body, 502)
                self.output = REPORT
                self.assertEqual(self.post("workbench/plan", body), REPORT)

    def test_invalid_scope_is_rejected_before_any_transfer(self):
        for confirm in (False, 1, "true", None):
            result = self.post("workbench/plan", dict(self.request, confirm=confirm), 403)
            self.assertEqual(result["error"]["code"], "CONFIRMATION_REQUIRED")
        for change in ({"elements": ELEMENTS * 2}, {"elements": [dict(ELEMENTS[0], role="password")]},
                       {"progress": ["x"] * 9}, {"source": {"rows": [["x"] * 33]}}, {"goal": " "}):
            with self.subTest(change=change):
                self.post("workbench/plan", dict(self.browser, **change), 422)
        self.assertFalse(self.model.requests)

    def test_voice_preserves_only_reviewed_text_turns_and_cannot_approve(self):
        self.output = {"reply": "项目进度周报"}
        result = self.post("voice/dialogue", dict(self.dialogue, audio="private-audio", task_id="not-sent"))
        self.assertEqual(result, self.output)
        self.assertEqual(self.model_input(), {"history": TURNS[:-1], "question": TURNS[-1]["text"]})
        for invalid in ({"action": "approve_once"}, {"reply": "好", "action": "approve_once"},
                        {"reply": " "}, {"reply": "x" * 601}, {"reply": [1]}):
            with self.subTest(invalid=invalid):
                self.output = invalid
                result = self.post("voice/dialogue", self.dialogue, 502)
                self.assertEqual(result["error"]["code"], "INVALID_MODEL_RESULT")
        self.assertEqual(self.plane.list_tasks(), [])

    def test_invalid_voice_history_never_reaches_the_provider(self):
        for turns in ([], TURNS[:2], TURNS * 3, [TURNS[1]], [dict(TURNS[0], text="a" * 1001)],
                      [dict(TURNS[0], role="system")], [dict(TURNS[0], audio="raw")]):
            with self.subTest(count=len(turns)):
                self.post("voice/dialogue", dict(self.dialogue, turns=turns), 422)
        self.assertFalse(self.model.requests)

    def test_both_model_routes_bind_the_reviewed_revision(self):
        self.plane.configure_provider(PROVIDER, model="changed")
        for route, body in (("workbench/plan", self.request), ("voice/dialogue", self.dialogue)):
            for revision in (self.destination["revision"], True, None):
                result = self.post(route, dict(body, revision=revision), 409)
                self.assertEqual(result["error"]["code"], "PROVIDER_CHANGED")
            self.post(route, dict(body, provider_id="demo"), 422)
        self.assertFalse(self.model.requests)

    def test_configuration_change_during_generation_discards_old_reply(self):
        def change_during_request(request):
            self.plane.configure_provider(PROVIDER, model="different")
            return self.respond(request)

        self.model.responder = change_during_request
        result = self.post("workbench/plan", self.request, 409)
        self.assertEqual(result["error"]["code"], "PROVIDER_CHANGED")
        self.assertNotIn(DOCUMENT["text"], str(result))
        self.assertEqual(len(self.model.requests), 1)

    def test_local_file_routes_reject_invalid_input_without_using_provider(self):
        self.post("office/read", {"filename": "x.docx", "data": "!invalid!"}, 422)
        self.post("office/read", {"filename": "x.xlsx", "data": "YmFk"}, 422)
        self.post("office/write", dict(DOCUMENT, kind="xlsm"), 422)
        self.post("office/write", dict(DOCUMENT, kind="xlsx", rows=[["x" * 2001]]), 422)
        self.assertFalse(self.model.requests)

    def test_per_route_post_limits_and_local_origin_checks(self):
        for route, limit in (("voice/dialogue", 64), ("workbench/plan", 384),
                             ("office/read", 6144), ("office/write", 384)):
            with self.subTest(route=route):
                # These requests must fail on headers alone. Sending a body after
                # an early close can reset the Windows socket before we read 4xx.
                self.post(route, None, 413, headers={"Content-Length": str(limit * 1024 + 1)})
                self.post(route, None, 403, headers={"Origin": "https://untrusted.invalid"})
                status, _, _ = http_request(self.server.port, "GET", "/api/v1/" + route)
                self.assertEqual(status, 405)
        self.assertFalse(self.model.requests)
