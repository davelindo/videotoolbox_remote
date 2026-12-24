#!/usr/bin/env python3
"""Behavioral checks for the media measurement tools, no hardware required."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bench_sustained import shared_rate, summaries
from bench_transport import recommend
from qualify_offline import client_traffic, compare, server_metrics, summarize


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


class OfflineTests(unittest.TestCase):
    def test_split_traffic_counts_both_sessions_and_ignores_empty_probe(self):
        log = """
            VT remote decode summary: packets=0 frames=0 bytes_in=10 bytes_out=20
            VT remote decode summary: packets=3 frames=3 bytes_in=50 bytes_out=900
            VT remote summary: frames=3 packets=3 bytes_in=850 bytes_out=20 max_inflight=3
        """
        self.assertEqual(client_traffic(log, "split", 3), {"to_mac_bytes": 900, "from_mac_bytes": 920})
        with self.assertRaises(ValueError):
            client_traffic(log, "packet", 3)
        with self.assertRaises(ValueError):
            client_traffic(log, "split", 4)

    def test_packet_accounting_requires_hardware_drain_and_matching_directions(self):
        log = """
            DECODE codec=h264 hardware=Optional(1)
            ENCODE codec=hevc hardware=1
            SUMMARY mode=transcode packets_in=3 packets_out=3 in=90B out=40B latency_samples=3 server_p95_ms=6 server_p99_ms=9 drain_ms=3
        """
        traffic = client_traffic(
            "VT remote transcode summary: packets_in=3 packets_out=3 bytes_in=90 bytes_out=40", "packet", 3)
        self.assertEqual(server_metrics(log, "packet", 3, traffic)["transcode_server_p95_ms"], 6)
        for bad in (log.replace("in=90B", "in=91B"), log.replace("hardware=1", "hardware=0"),
                    log.replace("drain_ms=3", ""), log.replace("latency_samples=3", "latency_samples=2")):
            with self.subTest(log=bad), self.assertRaises(ValueError):
                server_metrics(bad, "packet", 3, traffic)

    def test_traffic_saving_is_separate_from_throughput_and_resource_regressions(self):
        base = dict(fps=60, client_cpu_ms=4, to_mac_bytes=300, from_mac_bytes=700, encode_server_p95_ms=5)
        packet = dict(fps=55, client_cpu_ms=6, to_mac_bytes=8, from_mac_bytes=2, transcode_server_p95_ms=10)
        result = summarize({"split": [base], "packet": [packet]})
        self.assertEqual(result["traffic_ratio"], 0.01)
        self.assertAlmostEqual(result["throughput_ratio"], 55 / 60)
        self.assertCountEqual(result["worse"], ["fps", "client_cpu_ms"])

    def test_smaller_window_must_preserve_each_resource_budget(self):
        base = dict(fps=60, client_cpu_ms=4, to_mac_bytes=300, from_mac_bytes=700,
                    encode_server_p95_ms=50, daemon_peak_mib=80)
        fast = dict(base, encode_server_p95_ms=20, daemon_peak_mib=50)
        for key in base:
            slow = dict(fast, **{key: base[key] + (-1 if key == "fps" else 1)})
            with self.subTest(metric=key):
                result = summarize({"baseline": [base] * 3, "candidate": [fast, slow, slow]})
                self.assertEqual(result["worse"], [key])
        self.assertEqual(summarize({"baseline": [base], "candidate": [fast]})["worse"], [])

    def test_later_output_mismatch_stops_comparison_even_if_counts_agree(self):
        for changed in ("stream", "frames", "packets"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as tmp:
                args = SimpleNamespace(compare="packet", repeats=2, output=Path(tmp))
                runs = []

                def trial(args, route, directory):
                    directory.mkdir()
                    runs.append(route)
                    output = {"stream": "config", "frames": "pixels", "packets": "timing"}
                    if len(runs) == 3:
                        output[changed] = "different"
                    return {"metrics": {"fps": 50}, "output": output}

                with patch("qualify_offline.trial", trial), redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(ValueError, changed):
                        compare(args)
                self.assertEqual(runs, ["split", "packet", "packet"])
                self.assertFalse((args.output / "comparison.json").exists())
                last = json.loads((args.output / "2-packet/result.json").read_text())
                self.assertEqual(last["output"][changed], "different")


if __name__ == "__main__":
    unittest.main()
