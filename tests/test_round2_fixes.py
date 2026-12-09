import socket
import subprocess
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from PIL import Image

import src.apps.providers.network as net_mod
import src.apps.providers.text as text_mod
import src.process_tree as pt


def test_process_tree_magicmock_popen_does_not_invoke_taskkill(monkeypatch):
    mock_proc = MagicMock(spec=subprocess.Popen)
    mock_proc.pid = 42424
    mock_proc.poll.return_value = None
    mock_proc._handle = None
    tree = pt.ProcessTree(["cmd"], popen=lambda *a, **kw: mock_proc)
    monkeypatch.setattr(pt, "_DEFAULT_SUBPROCESS_RUN", Mock(side_effect=AssertionError("must not invoke taskkill")))

    tree.cleanup()

    mock_proc.terminate.assert_called()


def test_process_tree_windows_additive_taskkill_respects_was_alive(monkeypatch):
    proc = object.__new__(pt._DEFAULT_SUBPROCESS_POPEN)
    proc.pid = 54321
    proc._handle = None
    monkeypatch.setattr(pt.os, "name", "nt")
    monkeypatch.setattr(pt, "_kernel32", SimpleNamespace(TerminateJobObject=Mock(return_value=1), CloseHandle=Mock()))
    run_mock = Mock()
    monkeypatch.setattr(pt, "_DEFAULT_SUBPROCESS_RUN", run_mock)

    proc.poll = Mock(side_effect=[None, 0, 0])
    tree = pt.ProcessTree(["cmd"], popen=lambda *a, **kw: proc)
    tree._job = 999
    tree.terminate()
    run_mock.assert_called_once()
    assert "/PID" in run_mock.call_args.args[0]
    assert "54321" in run_mock.call_args.args[0]

    run_mock.reset_mock()
    proc.poll = Mock(return_value=0)
    tree2 = pt.ProcessTree(["cmd"], popen=lambda *a, **kw: proc)
    tree2._job = 999
    tree2.terminate()
    run_mock.assert_not_called()


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_process_tree_preserves_descendants_after_launcher_exit(monkeypatch, platform):
    # Keep the real Popen type so the taskkill/killpg fallback is eligible.
    proc = object.__new__(pt._DEFAULT_SUBPROCESS_POPEN)
    proc.pid = 54321
    proc._handle = 123
    proc.poll = Mock(return_value=0)
    proc.terminate = Mock()
    assign_job, taskkill, killpg = Mock(), Mock(), Mock()
    monkeypatch.setattr(pt, "os", SimpleNamespace(name=platform, killpg=killpg))
    monkeypatch.setattr(pt, "_assign_windows_job", assign_job, raising=False)
    monkeypatch.setattr(pt, "_DEFAULT_SUBPROCESS_RUN", taskkill)

    tree = pt.ProcessTree(["adapter"], popen=Mock(return_value=proc), preserve_descendants=True)
    assign_job.assert_not_called()
    assert tree._job is None
    tree.cleanup()
    taskkill.assert_not_called()
    killpg.assert_not_called()
    proc.terminate.assert_not_called()


def test_image_part_pins_validated_ip_and_blocks_dns_rebinding(monkeypatch):
    buffer = BytesIO()
    Image.new("RGB", (1, 1), "red").save(buffer, format="PNG")
    png = buffer.getvalue()
    raw_http_response = (
        b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n"
        + f"Content-Length: {len(png)}\r\nConnection: close\r\n\r\n".encode()
        + png
    )
    getaddrinfo_mock = Mock(side_effect=[
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))],
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))],
    ])
    monkeypatch.setattr(text_mod.socket, "getaddrinfo", getaddrinfo_mock)
    monkeypatch.setattr(net_mod.network_policy, "proxies_for", lambda _url: {})
    connected_addrs = []

    class FakeSocket:
        def __init__(self, *_args, **_kwargs):
            pass

        def connect(self, addr):
            connected_addrs.append(addr)

        def makefile(self, _mode, *_args, **_kwargs):
            return BytesIO(raw_http_response)

        def _noop(self, *_args, **_kwargs):
            pass

        setsockopt = settimeout = sendall = send = close = _noop

    monkeypatch.setattr(net_mod.socket, "socket", FakeSocket)

    part = text_mod.image_part("http://rebind.example.test/pic.png", {"timeout": 10})

    assert part["type"] == "image"
    assert part["media_type"] == "image/png"
    assert getaddrinfo_mock.call_count == 1
    assert connected_addrs == [("93.184.216.34", 80)]


def test_adapter_run_removes_dead_stream_and_cancels_cleanly_during_spawn(monkeypatch):
    import src.apps.studio_plugins.runner as runner

    assert not hasattr(runner.AdapterRun, "stream")
    run = runner.AdapterRun("demo")
    tree = SimpleNamespace(
        cleanup=Mock(),
        process=SimpleNamespace(stdout=BytesIO(b""), stderr=None, returncode=None, wait=Mock(return_value=0)),
    )

    def spawn(*args, **kwargs):
        assert run.condition._is_owned() is False
        run.cancel()
        return tree

    monkeypatch.setattr(runner, "_ProcessTree", spawn)
    run.execute(["adapter"], {}, lambda e: e, b"{}", use_params_file=False)

    assert run.cancelled is True
    assert run.done is True
    tree.cleanup.assert_called()
    assert run.events[-1][1]["cancelled"] is True
