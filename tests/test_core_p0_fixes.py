import threading
import time
from types import SimpleNamespace

import pytest


def test_start_backend_and_wait_handles_error_early_exit_timeout_and_ready():
    from main import start_backend_and_wait

    def fail_to_bind():
        raise OSError("in use")

    with pytest.raises(RuntimeError, match="in use"):
        start_backend_and_wait(SimpleNamespace(run=fail_to_bind, started=False), timeout=2)

    with pytest.raises(RuntimeError):
        start_backend_and_wait(SimpleNamespace(run=lambda: None, started=False), timeout=2)

    class BlockingServer:
        def __init__(self, *, ready):
            self.ready = ready
            self.started = False
            self.should_exit = False
            self.finished = threading.Event()

        def run(self):
            self.started = self.ready
            while not self.should_exit:
                time.sleep(0.01)
            self.finished.set()

    slow = BlockingServer(ready=False)
    try:
        with pytest.raises(TimeoutError):
            start_backend_and_wait(slow, timeout=0.1)
        assert slow.should_exit is True
    finally:
        slow.should_exit = True
        assert slow.finished.wait(5)

    ready = BlockingServer(ready=True)
    try:
        start_backend_and_wait(ready, timeout=2)
        assert ready.started is True
        assert ready.should_exit is False
    finally:
        ready.should_exit = True
        assert ready.finished.wait(5)
