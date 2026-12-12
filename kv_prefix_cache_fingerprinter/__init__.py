"""KV Prefix Cache Fingerprinter: deterministic prefix hashing & cache-bust auditing."""
from .core import (
    CacheAuditReport,
    CacheBusterWarning,
    CacheDiffItem,
    FingerprintError,
    KVPrefixFingerprinter,
    PromptSegment,
    SegmentFingerprint,
    SegmentKind,
)

__version__ = "0.1.0"
__all__ = [
    "CacheAuditReport",
    "CacheBusterWarning",
    "CacheDiffItem",
    "FingerprintError",
    "KVPrefixFingerprinter",
    "PromptSegment",
    "SegmentFingerprint",
    "SegmentKind",
]
