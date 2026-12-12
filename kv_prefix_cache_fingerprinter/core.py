"""Core canonicalizer, chained SHA-256 prefix hasher, and cache-bust diffing."""
import hashlib
import json
import math
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, List, Optional, Sequence, Tuple


class FingerprintError(ValueError):
    """Raised on invalid prompt segments or empty prefix sequences."""


class SegmentKind(str, Enum):
    SYSTEM = "system"
    TOOLS = "tools"
    FEW_SHOT = "few_shot"
    CONTEXT = "context"
    USER = "user"


_VOLATILE_PATTERNS = (
    ("iso_timestamp", re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")),
    ("uuid", re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")),
    ("request_nonce", re.compile(r"\b(?:nonce|request_id|trace_id)\s*[:=]\s*[A-Za-z0-9_-]{6,}\b", re.IGNORECASE)),
)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def _canonicalize_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonicalize_content(content: Any, kind: SegmentKind) -> str:
    """Normalizes prompt segment content deterministically for KV cache stability."""
    if isinstance(content, (dict, list)):
        return _canonicalize_json(content)
    if not isinstance(content, str):
        raise FingerprintError(f"Unsupported segment content type: {type(content).__name__}")

    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in normalized.split("\n")]
    collapsed = "\n".join(line for line in lines if line)

    if kind == SegmentKind.TOOLS and collapsed.startswith(("{", "[")):
        try:
            parsed = json.loads(collapsed)
            return _canonicalize_json(parsed)
        except json.JSONDecodeError:
            pass
    return collapsed


@dataclass(frozen=True)
class PromptSegment:
    """Single logical prefix segment in an LLM prompt."""
    segment_id: str
    kind: SegmentKind
    content: Any

    def __post_init__(self) -> None:
        if not self.segment_id.strip():
            raise FingerprintError("segment_id must be non-empty")


@dataclass(frozen=True)
class SegmentFingerprint:
    """Canonicalized segment with local SHA-256 and chained prefix SHA-256."""
    index: int
    segment_id: str
    kind: SegmentKind
    canonical_text: str
    segment_hash: str
    prefix_hash: str
    estimated_tokens: int


@dataclass(frozen=True)
class CacheBusterWarning:
    """Detected volatile token pattern that will likely bust KV prefix reuse."""
    segment_id: str
    pattern_name: str
    sample: str


@dataclass(frozen=True)
class CacheDiffItem:
    """Per-segment comparison between baseline and candidate prompt prefixes."""
    index: int
    segment_id: str
    status: str  # "hit", "mutated", "added", "removed"
    baseline_prefix_hash: Optional[str]
    candidate_prefix_hash: Optional[str]
    tokens_affected: int


@dataclass(frozen=True)
class CacheAuditReport:
    """Summary of KV prefix cache compatibility between two prompt sequences."""
    baseline_total_tokens: int
    candidate_total_tokens: int
    reusable_tokens: int
    invalidated_tokens: int
    prefix_reuse_ratio: float
    first_mismatch_index: Optional[int]
    diffs: Tuple[CacheDiffItem, ...]
    warnings: Tuple[CacheBusterWarning, ...]


class KVPrefixFingerprinter:
    """Computes chained prefix fingerprints and detects cache-busting mutations."""

    def fingerprint(self, segments: Sequence[PromptSegment]) -> Tuple[SegmentFingerprint, ...]:
        if not segments:
            raise FingerprintError("At least one PromptSegment is required")
        results: List[SegmentFingerprint] = []
        running_hash = "ROOT"
        for idx, seg in enumerate(segments):
            canon = canonicalize_content(seg.content, seg.kind)
            seg_payload = f"{seg.kind.value}:{canon}".encode("utf-8")
            seg_hash = hashlib.sha256(seg_payload).hexdigest()
            chain_payload = f"{running_hash}|{seg_hash}".encode("utf-8")
            prefix_hash = hashlib.sha256(chain_payload).hexdigest()
            running_hash = prefix_hash
            results.append(
                SegmentFingerprint(
                    index=idx,
                    segment_id=seg.segment_id,
                    kind=seg.kind,
                    canonical_text=canon,
                    segment_hash=seg_hash,
                    prefix_hash=prefix_hash,
                    estimated_tokens=_estimate_tokens(canon),
                )
            )
        return tuple(results)

    def detect_volatile_patterns(
        self, fingerprints: Sequence[SegmentFingerprint]
    ) -> Tuple[CacheBusterWarning, ...]:
        warnings: List[CacheBusterWarning] = []
        for fp in fingerprints:
            for name, regex in _VOLATILE_PATTERNS:
                match = regex.search(fp.canonical_text)
                if match:
                    warnings.append(
                        CacheBusterWarning(
                            segment_id=fp.segment_id,
                            pattern_name=name,
                            sample=match.group(0),
                        )
                    )
        return tuple(warnings)

    def diff_sequences(
        self,
        baseline: Sequence[PromptSegment],
        candidate: Sequence[PromptSegment],
    ) -> CacheAuditReport:
        base_fps = self.fingerprint(baseline)
        cand_fps = self.fingerprint(candidate)
        warnings = self.detect_volatile_patterns(cand_fps)

        base_total = sum(f.estimated_tokens for f in base_fps)
        cand_total = sum(f.estimated_tokens for f in cand_fps)

        max_len = max(len(base_fps), len(cand_fps))
        diffs: List[CacheDiffItem] = []
        first_mismatch: Optional[int] = None
        reusable = 0
        prefix_intact = True

        for i in range(max_len):
            b = base_fps[i] if i < len(base_fps) else None
            c = cand_fps[i] if i < len(cand_fps) else None
            if b is not None and c is not None:
                if prefix_intact and b.prefix_hash == c.prefix_hash:
                    status = "hit"
                    reusable += c.estimated_tokens
                else:
                    if first_mismatch is None:
                        first_mismatch = i
                    prefix_intact = False
                    status = "mutated" if b.segment_hash != c.segment_hash else "invalidated_downstream"
                diffs.append(
                    CacheDiffItem(
                        index=i,
                        segment_id=c.segment_id,
                        status=status,
                        baseline_prefix_hash=b.prefix_hash,
                        candidate_prefix_hash=c.prefix_hash,
                        tokens_affected=0 if status == "hit" else c.estimated_tokens,
                    )
                )
            elif b is None and c is not None:
                if first_mismatch is None:
                    first_mismatch = i
                prefix_intact = False
                diffs.append(
                    CacheDiffItem(
                        index=i,
                        segment_id=c.segment_id,
                        status="added",
                        baseline_prefix_hash=None,
                        candidate_prefix_hash=c.prefix_hash,
                        tokens_affected=c.estimated_tokens,
                    )
                )
            elif b is not None and c is None:
                if first_mismatch is None:
                    first_mismatch = i
                prefix_intact = False
                diffs.append(
                    CacheDiffItem(
                        index=i,
                        segment_id=b.segment_id,
                        status="removed",
                        baseline_prefix_hash=b.prefix_hash,
                        candidate_prefix_hash=None,
                        tokens_affected=b.estimated_tokens,
                    )
                )

        invalidated = cand_total - reusable
        ratio = round(reusable / cand_total, 4) if cand_total > 0 else 1.0
        return CacheAuditReport(
            baseline_total_tokens=base_total,
            candidate_total_tokens=cand_total,
            reusable_tokens=reusable,
            invalidated_tokens=invalidated,
            prefix_reuse_ratio=ratio,
            first_mismatch_index=first_mismatch,
            diffs=tuple(diffs),
            warnings=warnings,
        )
