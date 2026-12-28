"""文档隔离处理管线测试。

覆盖 diff 计算、拒宏、限时限容、子进程剥离密钥、原件不变、审批后另存副本。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from handrail.documents import DOC_MAX_BYTES, DOC_PROCESS_TIMEOUT, DocumentDiff, DocumentJobRunner
from handrail.server import ServerThread
from tests.helpers import http_request, new_plane


class DocumentDiffTests(unittest.TestCase):
    def test_cell_paragraph_and_row_counts(self):
        source = {"title": "旧", "text": "第一段\n第二段", "rows": [["a", "b"], ["c", "d"]]}
        target = {"title": "新", "text": "第一段\n改", "rows": [["a", "x"], ["c", "d"], ["e", "f"]]}
        diff = DocumentDiff.compute(source, target)
        self.assertEqual(diff["cells_changed"], 3)
        self.assertEqual(diff["paragraphs_changed"], 1)
        self.assertEqual(diff["rows_added"], 1)
        self.assertEqual(diff["rows_removed"], 0)
        self.assertTrue(diff["title_changed"])
        self.assertIn("单元格变更 3 处", diff["summary"])
        self.assertEqual(DocumentDiff.compute(source, source)["summary"], "未检测到内容变更。")


class DocumentJobRunnerTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doc-test-"))
        self.addCleanup(self._cleanup)
        self.source = self.dir / "data.csv"
        self.source.write_bytes("部门,预算\n研发,10\n".encode("utf-8"))
        self.runner = DocumentJobRunner()
        self.addCleanup(self.runner.close)

    def _cleanup(self):
        for item in self.dir.glob("*"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    def test_constants_match_spec(self):
        self.assertEqual(DOC_MAX_BYTES, 50 * 1024 * 1024)
        self.assertEqual(DOC_PROCESS_TIMEOUT, 30.0)

    def test_plan_and_approved_save_keep_original_and_write_copy(self):
        before = self.source.read_bytes()
        result = self.runner.plan(str(self.source), {"rows": [["部门", "预算"], ["研发", "20"], ["测试", "5"]]})
        self.assertTrue(result["macro_free"])
        self.assertGreater(result["diff"]["cells_changed"], 0)
        self.assertEqual(self.source.read_bytes(), before)  # plan 后原件不变
        with self.assertRaisesRegex(Exception, "") as exc:
            self.runner.save(result["job_id"])  # 未审批
        self.assertEqual(getattr(exc.exception, "code", None), "APPROVAL_REQUIRED")
        self.assertEqual(self.source.read_bytes(), before)

        output = Path(self.runner.save(result["job_id"], approved=True, approval=result["approval_token"]))
        self.assertTrue(output.exists())
        self.assertNotEqual(output, self.source)
        self.assertEqual(self.source.read_bytes(), before)  # save 后原件仍不变
        self.assertEqual(output.read_text(encoding="utf-8-sig").splitlines(),
                         ["部门,预算", "研发,20", "测试,5"])
        # 作业一经另存即销毁，重复 save 需要重新审批
        with self.assertRaises(Exception) as exc2:
            self.runner.save(result["job_id"], approved=True, approval=result["approval_token"])
        self.assertEqual(getattr(exc2.exception, "code", None), "APPROVAL_REQUIRED")

    def test_unapproved_or_forged_or_expired_save_never_writes(self):
        result = self.runner.plan(str(self.source), {"rows": [["部门", "预算"], ["研发", "20"]]})
        for kwargs in ({}, {"approved": True}, {"approved": True, "approval": "forged"},
                       {"approved": False, "approval": result["approval_token"]}):
            with self.subTest(kwargs=kwargs), self.assertRaises(Exception) as exc:
                self.runner.save(result["job_id"], **kwargs)
            self.assertEqual(getattr(exc.exception, "code", None), "APPROVAL_REQUIRED")
        expired = DocumentJobRunner(ttl_seconds=-1.0)
        self.addCleanup(expired.close)
        job = expired.plan(str(self.source), {"rows": [["部门", "预算"], ["研发", "20"]]})
        with self.assertRaises(Exception) as exc2:
            expired.save(job["job_id"], approved=True, approval=job["approval_token"])
        self.assertEqual(getattr(exc2.exception, "code", None), "APPROVAL_REQUIRED")

    def test_macro_extensions_are_rejected(self):
        for name in ("book.xlsm", "letter.docm", "deck.pptm", "addin.xlam"):
            path = self.dir / name
            path.write_bytes(b"macro")
            with self.subTest(name=name), self.assertRaises(Exception) as exc:
                self.runner.plan(str(path))
            self.assertEqual(getattr(exc.exception, "code", None), "DOC_MACRO_REJECTED")

    def test_oversize_file_is_rejected_before_processing(self):
        big = self.dir / "big.csv"
        big.write_bytes(b"a" * 300)
        runner = DocumentJobRunner(max_bytes=100)
        self.addCleanup(runner.close)
        with self.assertRaises(Exception) as exc:
            runner.plan(str(big))
        self.assertEqual(getattr(exc.exception, "code", None), "DOC_LIMIT_EXCEEDED")
        self.assertEqual(exc.exception.status, 413)

    def test_timeout_is_mapped_to_doc_process_timeout(self):
        with mock.patch("handrail.documents.subprocess.run",
                        side_effect=subprocess.TimeoutExpired(cmd="worker", timeout=DOC_PROCESS_TIMEOUT)):
            with self.assertRaises(Exception) as exc:
                self.runner.plan(str(self.source), {"rows": [["x"]]})
        self.assertEqual(getattr(exc.exception, "code", None), "DOC_PROCESS_TIMEOUT")

    def test_worker_environment_strips_api_keys(self):
        os.environ["OPENAI_API_KEY"] = "sk-should-not-leak"
        os.environ["HANDRAIL_TEST_SECRET"] = "top-secret"
        try:
            result = self.runner.plan(str(self.source), {"rows": [["部门", "预算"], ["研发", "20"]]})
            self.assertEqual(self.runner.last_worker_sensitive_env, [])
            self.assertNotIn("sk-should-not-leak", json.dumps(result, ensure_ascii=False))
            self.assertEqual(os.environ["OPENAI_API_KEY"], "sk-should-not-leak")  # 父进程环境未被污染
        finally:
            del os.environ["OPENAI_API_KEY"]
            del os.environ["HANDRAIL_TEST_SECRET"]

    def test_pdf_save_copies_original_without_text_rewrite(self):
        pdf = self.dir / "doc.pdf"
        content = b"BT /F1 12 Tf (Original) Tj ET"
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /Length " + str(len(content)).encode()
                        + b" >>\nstream\n" + content + b"\nendstream\nendobj\n%%EOF")
        before = pdf.read_bytes()
        result = self.runner.plan(str(pdf), {"text": "改变后的正文"})
        self.assertEqual(result["diff"]["paragraphs_changed"], 1)
        output = Path(self.runner.save(result["job_id"], approved=True, approval=result["approval_token"]))
        self.assertEqual(pdf.read_bytes(), before)
        self.assertEqual(output.read_bytes(), before)  # PDF 只读：受限另存为无损副本


class DocumentHttpTests(unittest.TestCase):
    def setUp(self):
        self.plane = new_plane()
        self.addCleanup(self.plane.repo.close)
        self.addCleanup(self.plane.shutdown)
        self.server = ServerThread(self.plane).start()
        self.addCleanup(self.server.stop)
        self.addCleanup(self.server.server.documents.close)
        self.dir = Path(tempfile.mkdtemp(prefix="doc-http-"))
        self.addCleanup(self._rmdir)
        self.source = self.dir / "data.csv"
        self.source.write_bytes("k,v\nx,1\n".encode("utf-8"))

    def _rmdir(self):
        for item in self.dir.glob("*"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            self.dir.rmdir()
        except OSError:
            pass

    def _post(self, route, body, expected=200):
        status, headers, payload = http_request(self.server.port, "POST", "/api/v1/" + route, body=body)
        self.assertEqual(status, expected, payload)
        self.assertEqual(headers["cache-control"], "no-store")
        return payload

    def test_plan_and_approved_save_via_source_path(self):
        before = self.source.read_bytes()
        plan = self._post("documents/plan", {"source_path": str(self.source), "filename": "data.csv",
                                             "edits": {"rows": [["k", "v"], ["x", "2"]]}})
        self.assertEqual(set(plan) >= {"diff", "job_id", "macro_free", "approval_token"}, True)
        self.assertTrue(plan["macro_free"])
        self._post("documents/save", {"job_id": plan["job_id"], "approved": False}, 403)
        self.assertEqual(self.source.read_bytes(), before)
        saved = self._post("documents/save", {"job_id": plan["job_id"], "approved": True,
                                              "approval": plan["approval_token"]})
        self.assertTrue(Path(saved["output_path"]).exists())
        self.assertEqual(self.source.read_bytes(), before)

    def test_base64_upload_plan_and_macro_rejection(self):
        raw = base64.b64encode("a,b\n1,2\n".encode("utf-8")).decode("ascii")
        plan = self._post("documents/plan", {"filename": "up.csv", "data": raw,
                                             "edits": {"rows": [["a", "b"], ["1", "3"]]}})
        self.assertIn("diff", plan)
        self.assertEqual(self._post("documents/plan", {"filename": "m.xlsm", "data": raw}, 422)["error"]["code"],
                         "DOC_MACRO_REJECTED")
        self._post("documents/plan", {"filename": "x.csv"}, 422)


if __name__ == "__main__":
    unittest.main()