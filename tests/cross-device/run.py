"""Loopback by default. --windows-fixture opts into real input in temporary test windows."""
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
from contextlib import nullcontext, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from handrail.companion import start_gateway
from handrail.drivers.desktop_stream import DesktopStream
from handrail.server import ServerThread
from tests.helpers import new_plane


@contextmanager
def relay_for_test(folder, openssl, public, desktop_cert):
    executable = folder / ("relay.exe" if os.name == "nt" else "relay")
    subprocess.run(["go", "build", "-o", executable, "./cmd/relay"], check=True, cwd=ROOT / "services/realtime-gateway")
    key, cert = folder / "relay-key.pem", folder / "relay.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                    "-nodes", "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=relay",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        control = f"127.0.0.1:{sock.getsockname()[1]}"
    proc = subprocess.Popen([executable, "-public", public, "-control", control, "-cert", cert, "-key", key,
                             "-desktop-cert", desktop_cert], stdout=subprocess.PIPE)
    try:
        assert proc.stdout.readline() == b"ready\n"
        context = ssl.create_default_context(cafile=str(cert))
        context.load_cert_chain(cert, key)  # Valid key pair, not the registered desktop.
        with socket.create_connection(("127.0.0.1", int(control.split(":")[1])), timeout=4) as connection:
            try:
                with context.wrap_socket(connection, server_hostname="127.0.0.1") as invalid:
                    assert invalid.recv(1) == b"", "relay accepted an unregistered desktop"
            except (ssl.SSLError, ConnectionResetError):
                pass
        yield {"relay": control, "relay_ca": cert}
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        proc.stdout.close()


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
        native = "--windows-fixture" in sys.argv
        if native:
            from native import native_plane
        use_relay = "--relay" in sys.argv
        relay = relay_for_test(path, openssl, origin[8:], cert) if use_relay else nullcontext({})
        with relay as options, native_plane(path) if native else nullcontext(new_plane()) as plane:
            if use_relay:
                # Replace only the monitor producer with changing synthetic payloads.
                def launch(args, **kwargs):
                    return subprocess.Popen([sys.executable, Path(__file__).with_name("test_frames.py")], **kwargs)
                plane.stream = DesktopStream(launch=launch)
            local = ServerThread(plane).start()
            try:
                start_gateway(local.server, gateway, "127.0.0.1", origin, cert, key, desktop=native, **options)
                subprocess.run(["node", Path(__file__).with_name("scenario.mjs"), local.base_url, *sys.argv[1:]],
                               check=True, timeout=50, env={**os.environ, "NODE_EXTRA_CA_CERTS": str(cert)})
            finally:
                if local.server.companion:
                    local.server.companion.close()
                local.stop()
                plane.shutdown()
                plane.repo.close()


if __name__ == "__main__":
    main()
