"""Account data isolation shared by HTTP requests and durable job execution.

The local namespace preserves the original single-user installation. Account
names never become filesystem paths; new namespaces are random server IDs.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import re

_namespace: ContextVar[str] = ContextVar("learnpilot_namespace", default="local")


def current_namespace() -> str:
    return _namespace.get()


@contextmanager
def tenant_scope(namespace: str):
    if namespace != "local" and not re.fullmatch(r"[0-9a-f]{32}", namespace):
        raise ValueError("Invalid account data namespace")
    marker = _namespace.set(namespace)
    try:
        yield
    finally:
        _namespace.reset(marker)
