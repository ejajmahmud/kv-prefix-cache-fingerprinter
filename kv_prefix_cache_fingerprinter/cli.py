"""CLI entrypoint for KV Prefix Cache Fingerprinter."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import FingerprintError, KVPrefixFingerprinter, PromptSegment, SegmentKind


def _load_segments(path: Path) -> List[PromptSegment]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        PromptSegment(
            segment_id=item["segment_id"],
            kind=SegmentKind(item["kind"]),
            content=item["content"],
        )
        for item in raw
    ]


def _demo_sequences():
    base = [
        PromptSegment("sys", SegmentKind.SYSTEM, "You are a deterministic code auditor."),
        PromptSegment("tools", SegmentKind.TOOLS, {"search": {"limit": 10, "mode": "bm25"}}),
        PromptSegment("user", SegmentKind.USER, "Inspect auth.py"),
    ]
    cand = [
        PromptSegment("sys", SegmentKind.SYSTEM, "You are a deterministic code auditor.\r\n"),
        PromptSegment("tools", SegmentKind.TOOLS, {"search": {"mode": "bm25", "limit": 10}}),
        PromptSegment("user", SegmentKind.USER, "Inspect billing.py"),
    ]
    return base, cand


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kv-prefix-cache-fingerprinter",
        description="Canonicalize prompt prefixes and audit KV cache-busting mutations.",
    )
    parser.add_argument("--baseline", type=str, help="Baseline JSON segments file.")
    parser.add_argument("--candidate", type=str, help="Candidate JSON segments file.")
    args = parser.parse_args(argv)

    try:
        if bool(args.baseline) != bool(args.candidate):
            raise FingerprintError("Provide both --baseline and --candidate together")
        if args.baseline and args.candidate:
            base = _load_segments(Path(args.baseline))
            cand = _load_segments(Path(args.candidate))
        else:
            base, cand = _demo_sequences()

        fp = KVPrefixFingerprinter()
        report = fp.diff_sequences(base, cand)
        payload = {
            "prefix_reuse_ratio": report.prefix_reuse_ratio,
            "reusable_tokens": report.reusable_tokens,
            "invalidated_tokens": report.invalidated_tokens,
            "first_mismatch_index": report.first_mismatch_index,
            "warnings": [
                {"segment_id": w.segment_id, "pattern": w.pattern_name, "sample": w.sample}
                for w in report.warnings
            ],
            "diffs": [
                {"index": d.index, "segment_id": d.segment_id, "status": d.status}
                for d in report.diffs
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0
    except (FingerprintError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
