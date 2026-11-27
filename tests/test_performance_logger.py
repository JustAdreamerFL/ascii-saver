import json
import tempfile
import unittest
from pathlib import Path

from _bootstrap import SRC  # noqa: F401

from gpu_accounting import GPUSampler, read_engine_counters
from performance_logger import JsonlRecorder, ProcessSampler, Sample, history, read_proc


def fake_stat(pid, utime=10, stime=5, start=100, rss_pages=100):
    fields = ["S"] + ["0"] * 51
    fields[11] = str(utime)
    fields[12] = str(stime)
    fields[19] = str(start)
    fields[21] = str(rss_pages)
    return f"{pid} (name with ) paren) " + " ".join(fields) + "\n"


class PerformanceLoggerTests(unittest.TestCase):
    def test_read_proc_parses_last_parenthesis(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "123").mkdir()
            (root / "123/stat").write_text(fake_stat(123), encoding="utf-8")
            ticks, rss, start = read_proc(123, root)
            self.assertEqual(ticks, 15)
            self.assertGreater(rss, 0)
            self.assertEqual(start, 100)

    def test_sampler_computes_cpu_and_summarizes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "123").mkdir()
            stat = root / "123/stat"
            stat.write_text(fake_stat(123, utime=10), encoding="utf-8")
            sampler = ProcessSampler(window_seconds=5, proc_root=root)
            first = sampler.sample(123, "DP-1", "beams", now=100.0)
            self.assertIsNone(first.cpu_percent)
            stat.write_text(fake_stat(123, utime=20), encoding="utf-8")
            second = sampler.sample(123, "DP-1", "beams", now=101.0)
            self.assertIsNotNone(second.cpu_percent)
            self.assertGreater(second.cpu_percent, 0)
            summary = sampler.summarize()[0]
            self.assertEqual((summary["monitor"], summary["effect"]), ("DP-1", "beams"))
            self.assertEqual(summary["samples"], 2)
            self.assertIsNotNone(summary["avg_cpu_percent"])

    def test_gpu_engine_counters_deduplicate_fd_handles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fdinfo = root / "123/fdinfo"
            fdinfo.mkdir(parents=True)
            for name, counter in (("3", 100), ("4", 100)):
                (fdinfo / name).write_text(
                    "drm-driver: amdgpu\ndrm-client-id: 7\ndrm-pdev: 0000:03:00.0\n"
                    f"drm-engine-render: {counter} ns\n",
                    encoding="utf-8",
                )
            (fdinfo / "5").write_text(
                "drm-driver: amdgpu\ndrm-client-id: 8\ndrm-pdev: 0000:03:00.0\n"
                "drm-engine-render: 50 ns\n",
                encoding="utf-8",
            )
            (fdinfo / "6").write_text(
                "drm-engine-render: 999 ns\n",
                encoding="utf-8",
            )
            counters = read_engine_counters(123, root)
            self.assertEqual(counters, {"render": 150})
            sampler = GPUSampler(root)
            self.assertIsNone(sampler.sample(123, 100, 10.0))
            (fdinfo / "3").write_text(
                "drm-driver: amdgpu\ndrm-client-id: 7\ndrm-pdev: 0000:03:00.0\n"
                "drm-engine-render: 1000000100 ns\n",
                encoding="utf-8",
            )
            (fdinfo / "4").write_text(
                "drm-driver: amdgpu\ndrm-client-id: 7\ndrm-pdev: 0000:03:00.0\n"
                "drm-engine-render: 1000000100 ns\n",
                encoding="utf-8",
            )
            (fdinfo / "5").write_text(
                "drm-driver: amdgpu\ndrm-client-id: 8\ndrm-pdev: 0000:03:00.0\n"
                "drm-engine-render: 1000000050 ns\n",
                encoding="utf-8",
            )
            sample = sampler.sample(123, 100, 11.0)
            self.assertGreater(sample["render"], 0)

    def test_recorder_and_windowed_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cache" / "performance.jsonl"
            recorder = JsonlRecorder(path)
            recorder.append(Sample(1.0, 123, "DP-1", "beams", 2.0, 10.0))
            self.assertIn("beams", path.read_text(encoding="utf-8"))
            path.write_text(
                json.dumps({"wall_timestamp": 0, "effect": "old"}) + "\n" +
                json.dumps({"wall_timestamp": 9999999999, "effect": "new"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual([row["effect"] for row in history(path, seconds=1)], ["new"])


if __name__ == "__main__":
    unittest.main()
