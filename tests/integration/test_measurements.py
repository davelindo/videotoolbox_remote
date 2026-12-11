#!/usr/bin/env python3
"""Behavioral checks for the media measurement tools, no hardware required."""

import unittest

from bench_sustained import shared_rate, summaries
from bench_transport import recommend


class MeasurementTests(unittest.TestCase):
    def test_throughput_includes_the_slow_client_and_start_skew(self):
        seconds, fps = shared_rate([
            {"started": 10, "finished": 11, "frames": 60},
            {"started": 10.5, "finished": 13, "frames": 30},
        ])
        self.assertEqual(seconds, 3)
        self.assertEqual(fps, 30)

    def test_summary_keeps_delivery_and_media_measurements_separate(self):
        rows, _, _ = summaries(
            "SUMMARY mode=transcode packets_in=62 packets_out=36 latency_samples=36 "
            "first_output_ms=820.2 server_p95_ms=11.5 peak_pending=13 drain_ms=4.5"
        )
        self.assertEqual(rows[0]["latency_samples"], rows[0]["packets_out"])
        self.assertEqual(rows[0]["server_p95_ms"], 11.5)
        self.assertEqual(rows[0]["first_output_ms"], 820.2)
        self.assertEqual(rows[0]["peak_pending"], 13)
        self.assertEqual(rows[0]["drain_ms"], 4.5)

    def test_choice_reserves_headroom_then_minimizes_client_cpu(self):
        raw = {"wire": "none", "fps": 32, "cpu_ms": 2}
        fast = {"wire": "lz4", "fps": 42, "cpu_ms": 5}
        dense = {"wire": "zstd", "fps": 53, "cpu_ms": 8}
        rows = [raw, fast, dense]
        self.assertEqual(recommend(rows, 24), raw)
        self.assertEqual(recommend(rows, 30), fast)
        self.assertEqual(recommend(rows, 50), dense)
        self.assertIsNone(recommend(rows, 60))
        self.assertIsNone(recommend([], 30))


if __name__ == "__main__":
    unittest.main()
