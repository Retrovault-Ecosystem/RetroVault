"""Bounded read-only cleanup diagnostics. Never retries cleanup operations."""
from dataclasses import dataclass

@dataclass(frozen=True)
class CleanupDiagnostic:
    errors: tuple

def read_cleanup(source):
    try:
        hook=getattr(source,'cleanup_diagnostic',None)
        if hook is None:return () # Legacy ports have no diagnostic contract.
        result=hook()
        if (type(result) is not CleanupDiagnostic or type(result.errors) is not tuple or
            len(result.errors)>8 or any(type(x) is not str or len(x)>256 for x in result.errors)):
            return ('cleanup diagnostic invalid',)
        return result.errors
    except Exception:
        return ('cleanup diagnostic unavailable',)
