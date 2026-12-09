"""Cancellable project text requests. IDs contain no prompts or credentials."""
from contextlib import contextmanager
from contextvars import ContextVar
import threading
import time
import uuid


class TextCancelled(ValueError):
    def __init__(self):
        super().__init__('已停止本次文本生成，未保存分镜草稿；在线供应商是否停止计算或计费由其接口决定。')


class Operation:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.RLock()
        self.started = False
        self.status = 'pending'
        self.updated = time.monotonic()

    def check(self):
        if self.event.is_set():
            raise TextCancelled()


current = ContextVar('script_toolbox_text_operation', default=None)
_lock = threading.RLock()
_operations = {}


def canonical(ident):
    """Normalize a caller-supplied operation ID; ValueError when it is not a UUID."""
    return str(uuid.UUID(ident))


def _prune_expired_locked(now: float | None = None) -> None:
    # Keep stopped-before-start IDs for the same lifetime as finished IDs.
    if now is None:
        now = time.monotonic()
    for key, item in list(_operations.items()):
        if item.status != 'running' and now - item.updated > 3600:
            del _operations[key]


def _get(owner, ident):
    key = (owner, canonical(ident))
    with _lock:
        _prune_expired_locked()
        if key not in _operations:
            if len(_operations) >= 2000:
                oldest_key = min(
                    (entry_key for entry_key, item in _operations.items() if item.status != 'running'),
                    key=lambda entry_key: _operations[entry_key].updated,
                    default=None,
                )
                if oldest_key is None:
                    raise ValueError('文本任务记录较多，请稍后再操作')
                del _operations[oldest_key]
            _operations[key] = Operation()
        return _operations[key]


def peek(owner, ident):
    """Read an operation without creating one, so a restart cannot mint a fresh task."""
    try:
        key = (owner, canonical(ident))
    except (ValueError, TypeError, AttributeError):
        return None
    with _lock:
        _prune_expired_locked()
        return _operations.get(key)


def reserve(owner, ident):
    """Create the operation before its persisted record so readers never see a gap."""
    return _get(owner, ident)


@contextmanager
def running(owner, ident):
    operation = _get(owner, ident)
    with operation.lock:
        operation.check()
        if operation.started:
            raise ValueError('此文本任务已经提交，不会重复调用模型')
        operation.started, operation.status = True, 'running'
    token = current.set(operation)
    try:
        yield operation
    finally:
        with operation.lock:
            if operation.status == 'running':
                operation.status = 'cancelled' if operation.event.is_set() else 'failed'
            operation.updated = time.monotonic()
        current.reset(token)


@contextmanager
def commit_result():
    """Serialize cancellation against saving a returned draft, never against HTTP."""
    operation = current.get()
    if operation is None:
        yield
        return
    with operation.lock:
        operation.check()
        yield
        operation.status = 'completed'


def cancel(owner, ident):
    operation = _get(owner, ident)
    with operation.lock:
        if operation.status not in ('completed', 'failed'):
            operation.event.set()
            operation.status = 'cancelled'
        operation.updated = time.monotonic()
        return {'status': operation.status}
