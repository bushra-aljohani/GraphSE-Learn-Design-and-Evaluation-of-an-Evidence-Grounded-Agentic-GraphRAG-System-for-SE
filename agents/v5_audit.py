"""Optional per-request execution capture. Legacy agent calls are unchanged.

Use ContextVar instead of global monkey patches: parallel requests cannot
attribute model calls to another student's turn. The existing cost ledger is
still written by its established logger at application runtime.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import time
from eval.cost_ledger import log_run as legacy_log_run
_sink = ContextVar('v5_execution_sink', default=None)

@contextmanager
def capture(sink):
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)

def log_run(**kwargs):
    cost = legacy_log_run(**kwargs)
    sink = _sink.get()
    if sink is not None:
        request = kwargs.get('request') or {}
        messages = request.get('messages', [])
        prompt = '\n'.join((str(m.get('content', '')) for m in messages))
        sink({**kwargs, 'cost_usd': cost, 'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(), 'capture_status': 'complete' if request and kwargs.get('response') is not None else 'metadata_only'})
    return cost

def operation_failure(sink, operation, started, exc):
    sink({'step': operation, 'provider': None, 'model': None, 'latency_ms': round((time.monotonic() - started) * 1000, 1), 'error': type(exc).__name__, 'error_message': str(exc), 'capture_status': 'operation_error'})
