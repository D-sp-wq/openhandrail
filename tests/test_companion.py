import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from handrail.companion import Companion
from handrail.domain import AppError
from handrail.server import ServerThread
from tests.helpers import GateDemoProvider, http_request, new_plane, wait_for


class CompanionTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.bridge = Companion(self.plane, "https://pc.example", "1" * 64)
        self.key = secrets.token_hex(32)
        self.device = None

    def call(self, op, **data):
        msg = dict(instance=self.bridge.instance, op=op, nonce=secrets.token_hex(16),
                   issued_at=int(time.time()), device_id=self.device)
        return self.bridge.message(self.key, {**msg, **data})

    def pair(self, *extras):
        ticket = self.bridge.admin("pair", {})["qr"]["ticket"]
        self.device = self.call("claim", name="手机", ticket=ticket)["device"]["id"]
        return self.bridge.admin("confirm", dict(id=self.device, scopes=list(extras)))

    def check_error(self, code, op, **data):
        with self.assertRaises(AppError) as error:
            self.call(op, **data)
        self.assertEqual(error.exception.code, code)

    def submit(self, goal="给团队发送消息：确认", **data):
        return self.call("submit", goal=goal, mode="act", idempotency_key="1" * 32, **data)["task"]["id"]

    def test_local_api_boundaries(self):
        server = ServerThread(self.plane).start()
        self.addCleanup(server.stop)
        path = "/api/v1/companion/"
        self.assertEqual(http_request(server.port, "GET", path + "list")[0], 404)
        server.server.companion = self.bridge
        self.assertEqual(http_request(server.port, "POST", path + "message", body={})[0], 403)
        status, _, _ = http_request(server.port, "POST", path + "pair", body={},
                                    headers={"Origin": "https://example.org"})
        self.assertEqual(status, 403)
        self.assertIsNone(self.bridge.ticket)
        self.assertEqual(http_request(server.port, "GET", "/api/v1/system")[2]["remote_pairing"], "enabled")

    def test_once_only_claim_and_pending(self):
        ticket = self.bridge.admin("pair", {})["qr"]["ticket"]
        def attempt(_):
            try:
                return self.call("claim", name="手机", ticket=ticket)["device"]["id"]
            except AppError as exc:
                self.assertEqual(exc.code, "PAIRING_EXPIRED")
        with ThreadPoolExecutor(4) as pool:
            winners = list(filter(None, pool.map(attempt, range(4))))
        self.assertEqual(len(winners), 1)
        self.device = winners[0]
        self.check_error("NOT_CONFIRMED", "submit")
        self.assertEqual(self.plane.list_tasks(), [])

    def test_expired_qr_and_device(self):
        ticket = self.bridge.admin("pair", {})["qr"]["ticket"]
        with patch("time.time", return_value=time.time() + 120):
            self.check_error("PAIRING_EXPIRED", "claim", name="手机", ticket=ticket)
        self.pair()
        with patch("time.time", return_value=time.time() + 28800):
            self.check_error("DEVICE_REVOKED", "status")

    def test_device_binding_and_replay(self):
        self.pair()
        nonce = secrets.token_hex(16)
        self.call("status", nonce=nonce)
        self.check_error("REPLAY", "status", nonce=nonce)
        self.check_error("CLOCK_SKEW", "list", issued_at=int(time.time()) - 31)
        self.check_error("DEVICE_REVOKED", "status", instance="another")
        self.key = secrets.token_hex(32)
        self.check_error("DEVICE_REVOKED", "status")

    def test_default_scopes_isolation_and_idempotency(self):
        self.pair()
        tid = self.submit(provider_id="openai")
        self.assertEqual(tid, self.submit())
        self.assertEqual(self.plane.get_task(tid)["provider_id"], "demo")
        self.check_error("IDEMPOTENCY_CONFLICT", "submit", goal="变化", idempotency_key="1" * 32)
        self.check_error("CAPABILITY_NOT_GRANTED", "approve_once", task_id=tid)
        self.check_error("CAPABILITY_NOT_GRANTED", "stop", task_id=tid)
        self.assertEqual(len(self.call("list")["tasks"]), 1)
        self.pair("approve_action", "control_task")
        self.assertEqual(self.call("list")["tasks"], [])
        for op in ("detail", "stop", "approve_once"):
            self.check_error("TASK_NOT_FOUND", op, task_id=tid)

    def test_revoked_sessions(self):
        self.pair()
        self.bridge.admin("revoke", {"id": self.device})
        self.check_error("DEVICE_REVOKED", "list")
        self.pair()
        self.call("disconnect")
        self.check_error("DEVICE_REVOKED", "status")

    def test_approval_binding_and_cursor(self):
        self.pair("approve_action")
        tid = self.submit()
        task = wait_for(self.plane, tid, {"waiting_approval"})
        pending = task["pending_approval"]
        args = dict(task_id=tid, step_seq=pending["step_seq"], expected_version=task["version"])
        self.check_error("ACTION_HASH_MISMATCH", "approve_once", **args, action_hash="0" * 64)
        events = self.call("detail", task_id=tid)
        self.assertNotIn("payload", events["events"][0])
        self.call("approve_once", **args, action_hash=pending["action_hash"])
        self.check_error("TASK_VERSION_CONFLICT", "approve_once", **args, action_hash=pending["action_hash"])
        wait_for(self.plane, tid, {"completed"})
        diff = self.call("detail", task_id=tid, after=events["next_cursor"])
        self.assertEqual(diff["events"][0]["seq"], events["next_cursor"] + 1)
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])
        self.assertNotIn(tid, self.plane._private_sandboxes)

    def test_each_mobile_task_keeps_its_own_draft_across_approval(self):
        self.pair("approve_action")
        first = self.submit("给团队发送消息：甲")
        t1 = wait_for(self.plane, first, {"waiting_approval"})
        second = self.call("submit", goal="给团队发送消息：乙", mode="act",
                           idempotency_key="2" * 32)["task"]["id"]
        wait_for(self.plane, second, {"waiting_approval"})
        first_driver, second_driver = (self.plane._private_sandboxes[k] for k in [first, second])
        self.call("approve_once", task_id=first, expected_version=t1["version"],
                  action_hash=t1["pending_approval"]["action_hash"], step_seq=2)
        wait_for(self.plane, first, {"completed"})
        self.assertEqual(first_driver.snapshot()["messages"]["outbox"], ["甲"])
        self.assertEqual(second_driver.snapshot()["messages"], {"draft": "乙", "outbox": []})
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
        self.plane.stop_task(second)
        self.assertFalse(self.plane._private_sandboxes)

    def test_expired_approval_never_executes(self):
        self.pair("approve_action")
        tid = self.submit()
        task = wait_for(self.plane, tid, {"waiting_approval"})
        pending = task["pending_approval"]
        pending["expires_at"] = "2001-01-01T00:00:00Z"
        self.plane.repo.save_task(task)
        self.check_error("APPROVAL_EXPIRED", "approve_once", task_id=tid, step_seq=pending["step_seq"],
                         action_hash=pending["action_hash"], expected_version=task["version"])
        self.assertEqual(self.plane.driver.snapshot()["messages"]["outbox"], [])

    def test_pause_resume_and_stop_ignores_stale_version(self):
        self.pair("control_task")
        provider = GateDemoProvider()
        self.addCleanup(provider.gate.set)
        self.plane._provider_locked = lambda _: provider
        tid = self.submit()
        self.assertTrue(provider.started.wait(2))
        version = self.plane.get_task(tid)["version"]
        paused = self.call("pause", task_id=tid, expected_version=version)["task"]
        self.assertEqual(paused["status"], "paused")
        self.check_error("TASK_VERSION_CONFLICT", "resume", task_id=tid, expected_version=version)
        resumed = self.call("resume", task_id=tid, expected_version=paused["version"])["task"]
        self.assertEqual(resumed["status"], "planning")
        self.assertEqual(self.call("stop", task_id=tid, expected_version=version)["task"]["status"], "stopped")
        self.assertEqual(self.plane.driver.snapshot()["executed_count"], 0)
