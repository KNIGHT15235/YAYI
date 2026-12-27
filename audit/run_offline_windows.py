"""Local Windows adapter: allow only asyncio's connected loopback socket pair."""
import runpy
import socket
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

native_connect = socket.socket.connect

def loop_socketpair(family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0):
    if family not in (socket.AF_INET, socket.AF_INET6) or type != socket.SOCK_STREAM or proto != 0:
        raise ValueError("Unsupported internal socketpair")
    host = "127.0.0.1" if family == socket.AF_INET else "::1"
    with socket.socket(family, type, proto) as listener:
        listener.bind((host, 0))
        listener.listen(1)
        client = socket.socket(family, type, proto)
        try:
            native_connect(client, listener.getsockname())
            server, _ = listener.accept()
        except BaseException:
            client.close()
            raise
    if server.getsockname() != client.getpeername() or client.getsockname() != server.getpeername():
        server.close()
        client.close()
        raise ConnectionError("Unexpected socketpair peer")
    return server, client

socket.socketpair = loop_socketpair

# The Linux attachment module creates /tmp/chat_attachments at import time.
# Redirect only this test fixture location; product code and other paths stay real.
fixture_dir = tempfile.TemporaryDirectory(prefix="yayi-test-")
attachment_temp = Path(fixture_dir.name)
native_makedirs = os.makedirs
native_load = unittest.TestLoader.loadTestsFromNames

def load_with_windows_temp(self, *args, **kwargs):
    def make_test_directory(path, *more, **options):
        if os.fspath(path).replace("\\", "/") == "/tmp/chat_attachments":
            path = str(attachment_temp)
        return native_makedirs(path, *more, **options)
    with patch("os.makedirs", make_test_directory):
        suite = native_load(self, *args, **kwargs)
    module = sys.modules.get("router.attachment_router")
    if module is not None:
        module.UPLOAD_DIR = str(attachment_temp)
    return suite

unittest.TestLoader.loadTestsFromNames = load_with_windows_temp
if len(sys.argv) == 1:
    sys.argv.append("--quiet")
try:
    runpy.run_path(str(Path(__file__).with_name("run_offline_regressions.py")), run_name="__main__")
finally:
    fixture_dir.cleanup()
