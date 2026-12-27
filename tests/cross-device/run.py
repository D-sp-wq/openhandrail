"""Run an ephemeral loopback integration test. No phone, LAN, cloud or real input."""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from handrail.companion import start_gateway
from handrail.server import ServerThread
from tests.helpers import new_plane


def main():
    openssl = shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        gateway = path / ("gateway.exe" if os.name == "nt" else "gateway")
        subprocess.run(["go", "build", "-o", gateway, "."], check=True, cwd=ROOT / "services/realtime-gateway")
        key, cert = path / "key.pem", path / "cert.pem"
        subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1"], check=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
        plane = new_plane()
        local = ServerThread(plane).start()
        try:
            start_gateway(local.server, gateway, "127.0.0.1", origin, cert, key)
            subprocess.run(["node", Path(__file__).with_name("scenario.mjs"), local.base_url],
                           check=True, timeout=40, env={**os.environ, "NODE_EXTRA_CA_CERTS": str(cert)})
        finally:
            if local.server.companion:
                local.server.companion.close()
            local.stop()
            plane.shutdown()
            plane.repo.close()


if __name__ == "__main__":
    main()
