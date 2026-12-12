"""Unit tests for kv_prefix_cache_fingerprinter."""
import io
import json
import unittest
from contextlib import redirect_stdout

from kv_prefix_cache_fingerprinter import (
    FingerprintError,
    KVPrefixFingerprinter,
    PromptSegment,
    SegmentKind,
)
from kv_prefix_cache_fingerprinter.cli import main


class TestKVPrefixCacheFingerprinter(unittest.TestCase):
    def test_json_tool_key_reordering_preserves_prefix_hash(self):
        fp = KVPrefixFingerprinter()
        base = [
            PromptSegment("sys", SegmentKind.SYSTEM, "Be concise."),
            PromptSegment("tools", SegmentKind.TOOLS, {"z": 1, "a": {"d": 4, "c": 3}}),
        ]
        cand = [
            PromptSegment("sys", SegmentKind.SYSTEM, "Be concise.  \r\n"),
            PromptSegment("tools", SegmentKind.TOOLS, '{"a":{"c":3,"d":4},"z":1}'),
        ]
        report = fp.diff_sequences(base, cand)
        self.assertEqual(report.prefix_reuse_ratio, 1.0)
        self.assertIsNone(report.first_mismatch_index)

    def test_early_mutation_invalidates_downstream_segments(self):
        fp = KVPrefixFingerprinter()
        base = [
            PromptSegment("sys", SegmentKind.SYSTEM, "Policy v1"),
            PromptSegment("tools", SegmentKind.TOOLS, {"k": 1}),
            PromptSegment("user", SegmentKind.USER, "Hello"),
        ]
        cand = [
            PromptSegment("sys", SegmentKind.SYSTEM, "Policy v2"),
            PromptSegment("tools", SegmentKind.TOOLS, {"k": 1}),
            PromptSegment("user", SegmentKind.USER, "Hello"),
        ]
        report = fp.diff_sequences(base, cand)
        self.assertEqual(report.first_mismatch_index, 0)
        self.assertEqual(report.reusable_tokens, 0)
        self.assertEqual(report.diffs[1].status, "invalidated_downstream")

    def test_volatile_pattern_detection(self):
        fp = KVPrefixFingerprinter()
        segs = [
            PromptSegment(
                "sys",
                SegmentKind.SYSTEM,
                "Now=2026-12-12T10:20:30 trace_id=abc12345 uuid=123e4567-e89b-12d3-a456-426614174000",
            )
        ]
        fps = fp.fingerprint(segs)
        warnings = fp.detect_volatile_patterns(fps)
        names = {w.pattern_name for w in warnings}
        self.assertEqual(names, {"iso_timestamp", "uuid", "request_nonce"})

    def test_added_and_removed_segments(self):
        fp = KVPrefixFingerprinter()
        base = [
            PromptSegment("sys", SegmentKind.SYSTEM, "Sys"),
            PromptSegment("user", SegmentKind.USER, "Q1"),
        ]
        cand = [PromptSegment("sys", SegmentKind.SYSTEM, "Sys")]
        report = fp.diff_sequences(base, cand)
        self.assertEqual(report.diffs[1].status, "removed")
        self.assertEqual(report.first_mismatch_index, 1)

    def test_invalid_segments_raise(self):
        fp = KVPrefixFingerprinter()
        with self.assertRaises(FingerprintError):
            PromptSegment("   ", SegmentKind.SYSTEM, "x")
        with self.assertRaises(FingerprintError):
            fp.fingerprint([])
        with self.assertRaises(FingerprintError):
            fp.fingerprint([PromptSegment("sys", SegmentKind.SYSTEM, 12345)])

    def test_cli_demo_and_error_handling(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main([])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertGreater(data["prefix_reuse_ratio"], 0.0)
        self.assertEqual(data["first_mismatch_index"], 2)
        self.assertEqual(main(["--baseline", "only_one.json"]), 1)


if __name__ == "__main__":
    unittest.main()
