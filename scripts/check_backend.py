"""Run backend regressions with disposable data and no network or child process.

Usage: .venv/Scripts/python.exe -I -X utf8 scripts/check_backend.py [tests/path.py]
Each run retains its log and fixtures under work/backend-checks/run-<unique-id>.
"""
from __future__ import annotations

import faulthandler
import os
from pathlib import Path
import platform
import socket
import sys
import tempfile
import threading
import uuid


def main():
    root = Path(__file__).resolve().parents[1]
    work = (root / 'work').resolve()
    if not work.is_relative_to(root) or work == root:
        raise RuntimeError('Backend test work directory must remain inside this checkout')
    targets = []
    for target in sys.argv[1:] or ['tests']:
        filename, *selector = target.split('::')
        path = (root / filename).resolve()
        if not path.is_relative_to(root / 'tests') or not path.exists():
            raise ValueError('Select an existing test path inside this checkout: ' + filename)
        targets.append('::'.join([str(path), *selector]))
    run = (work / 'backend-checks' / ('run-' + uuid.uuid4().hex)).resolve()
    if not run.is_relative_to(work):
        raise RuntimeError('Backend test run escaped the work directory')
    run.mkdir(parents=True)
    runtime, temp = run / 'runtime', run / 'temp'
    runtime.mkdir()
    temp.mkdir()
    for key in list(os.environ):
        name = key.upper()
        if any(marker in name for marker in ('API_KEY', 'ACCESS_KEY', 'SECRET', 'TOKEN', 'CREDENTIAL')) or name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'):
            os.environ.pop(key, None)
    os.environ.update(
        SCRIPT_TOOLBOX_DATA_DIR=str(runtime), LUMENX_DATA_DIR=str(runtime),
        LUMENX_LOG_DIR=str(runtime / 'logs'), SCRIPT_TOOLBOX_TEST_RUN_DIR=str(run),
        SCRIPT_TOOLBOX_PRELOAD_DEMUCS='false', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
        PYTHONUTF8='1', TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
    )
    os.environ.pop('SCRIPT_TOOLBOX_DEMO', None)
    os.chdir(run)
    tempfile.tempdir = str(temp)
    sys.path.insert(0, str(root))
    # The Windows platform fallback runs cmd.exe to get the OS version.
    # Supply OS facts directly while keeping child-process execution disabled.
    if sys.platform == 'win32':
        version = sys.getwindowsversion()
        platform._uname_cache = platform.uname_result(
            'Windows', socket.gethostname(), str(version.major),
            '.'.join(map(str, (version.major, version.minor, version.build))),
            os.environ.get('PROCESSOR_ARCHITECTURE', ''),
        )
    pair_state = threading.local()
    original_pair = socket.socketpair

    def local_pair(*args, **kwargs):
        pair_state.active = True
        pair_state.listener = None
        try:
            return original_pair(*args, **kwargs)
        finally:
            pair_state.active = False
            pair_state.listener = None

    socket.socketpair = local_pair

    def guard(event, args):
        if event == 'socket.bind' and args[0].family in (socket.AF_INET, socket.AF_INET6):
            address = args[1]
            if not (getattr(pair_state, 'active', False) and address[0] in ('127.0.0.1', '::1') and address[1] == 0):
                raise RuntimeError('TEST: listening ports disabled except the internal socketpair')
            pair_state.listener = args[0]
        if event == 'socket.connect' and args[0].family in (socket.AF_INET, socket.AF_INET6):
            listener = getattr(pair_state, 'listener', None)
            address = args[1]
            if not (getattr(pair_state, 'active', False) and listener is not None and address[:2] == listener.getsockname()[:2]):
                raise RuntimeError('TEST: network connections disabled; mock the HTTP transport')
        if event in ('socket.getaddrinfo', 'socket.sendto'):
            raise RuntimeError('TEST: external name resolution and datagrams disabled')
        if event in ('subprocess.Popen', 'os.system', 'os.posix_spawn', 'os.exec', 'os.spawn', 'os.startfile', 'os.startfile/2'):
            raise RuntimeError('TEST: child processes disabled; mock the process boundary')

    sys.addaudithook(guard)
    import pytest

    log_path = run / 'pytest.log'
    with log_path.open('w', encoding='utf-8', buffering=1) as log:
        class Tee:
            def __init__(self, stream):
                self.stream = stream
            def write(self, value):
                log.write(value)
                return self.stream.write(value)
            def flush(self):
                log.flush()
                self.stream.flush()
            def __getattr__(self, name):
                return getattr(self.stream, name)

        original_out, original_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = Tee(original_out), Tee(original_err)
        faulthandler.dump_traceback_later(180, file=log, exit=True)
        try:
            print('Isolated backend evidence: ' + str(run), flush=True)
            return pytest.main([
                *targets, '-q', '--tb=short', '--basetemp=' + str(run / 'pytest'),
                '-o', 'cache_dir=' + str(run / 'pytest-cache'),
            ])
        finally:
            faulthandler.cancel_dump_traceback_later()
            sys.stdout, sys.stderr = original_out, original_err


if __name__ == '__main__':
    raise SystemExit(main())
