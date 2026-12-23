"""One synchronous attempt. Adapters are supplied by reviewed code, never by cards."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

Value = TypeVar("Value")


@dataclass(frozen=True)
class Target:
    app: str
    pid: int
    window: str
    tab: str
    scope: str  # Document or folder identity. A caption is not an identity.


@dataclass(frozen=True)
class Focus:
    target: Target
    generation: int  # Increment on every observed switch, even when returning to A.


@dataclass(frozen=True)
class Result:
    status: str
    reason: str
    attempts: int
    observed: object = None


class DialogOpen(Exception):
    pass


class Ambiguous(Exception):
    pass


def probe(
    target: Target,
    expected: Value,
    *,
    focus: Callable[[], Focus],
    perform: Callable[[Target], object],
    read: Callable[[Target], Value],
) -> Result:
    """Bind, recheck, dispatch once, then bracket the independent observation."""
    attempts = 0

    def stop(reason):
        return Result("offen" if attempts else "gestoppt", reason, attempts)

    try:
        initial = focus()
        if initial.target != target or focus() != initial:
            return stop("target_before")
        attempts = 1  # Even a timeout may follow a completed dispatch.
        perform(target)  # Its return value is never evidence.
        if focus() != initial:
            return stop("target_after")
        observed = read(target)
        if focus() != initial:
            return stop("target_during_read")
        if observed != expected:
            return Result("offen", "mismatch", attempts, observed)
        return Result("bestätigt", "exact_readback", attempts, observed)
    except PermissionError:
        return stop("permission")
    except DialogOpen:
        return stop("dialog")
    except Ambiguous:
        return stop("ambiguous")
    except TimeoutError:
        return stop("timeout")
    except OSError:
        return stop("unavailable")
