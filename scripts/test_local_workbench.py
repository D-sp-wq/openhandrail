"""Local-only smoke test. Bring your own llama-server binary and GGUF model."""
import argparse
import json
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from handrail import workbench
from handrail.runtime import ControlPlane
from handrail.storage import Repository


def check(base):
    plane = ControlPlane(Repository(":memory:"))
    try:
        provider = "openai-compatible"
        configured = plane.configure_provider(provider, model="handrail-test", base_url=base)
        common = dict(provider_id=provider, revision=configured["config"]["revision"])
        result = workbench.plan(plane, dict(**common, confirm=True, goal="写一份中文项目周报，保留项目和负责人两列表格。",
            source={"title": "进展", "text": "本周测试完成，等待验收。", "rows": [["项目", "负责人"], ["客户端", "小林"], ["服务端", "小张"]]}))
        print("report", json.dumps(result, ensure_ascii=False), flush=True)
        assert result["kind"] == "document" and result["text"] and len(result["rows"]) >= 3
        for kind in ("docx", "xlsx"):
            data = workbench.write_file({**result, "kind": kind})
            source = workbench.read_file(dict(**data, filename="test." + kind))
            assert result["rows"] == source["rows"]
            print(kind, "readback OK", flush=True)
        reply = workbench.dialogue(plane, dict(**common, turns=[
            {"role":"user", "text":"我想在星期五提交报告。"},
            {"role":"assistant", "text":"好，我可以帮你起草。"},
            {"role":"user", "text":"我打算星期几提交报告？只回答星期几。"}]))
        print("dialogue",reply, flush=True)
        assert "五" in reply["reply"]
        action = workbench.plan(plane, dict(**common, confirm=True, browser=True, progress=[],
            goal="Click the button named Details. Return the click JSON only.",
            elements=[dict(id="e1",name="Details",role="button")], source={"title":"Products","text":"Details"}))
        print("proposal", action, flush=True)
        assert action == {"kind":"click","id":"e1"}
    finally:
        plane.shutdown()
        plane.repo.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with subprocess.Popen([str(args.server.resolve()), "-m", str(args.model.resolve()), "--host", "127.0.0.1",
                           "--port", str(port), "--alias", "handrail-test", "--no-webui", "-c", "8192",
                           "-np", "1", "-t", "6"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            for _ in range(90):
                if proc.poll() is not None:
                    raise RuntimeError(f"Local server exited during startup ({proc.returncode})")
                try:
                    with urllib.request.urlopen(origin + "/health", timeout=2) as health:
                        if health.status == 200:
                            break
                except OSError:
                    time.sleep(.5)
            else:
                raise TimeoutError("Local server did not become ready")
            check(origin + "/v1")
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
