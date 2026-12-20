# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Unit tests of race/ (config, prices, task file, parsing, report, scans). No Docker, no network."""

import sys
import tempfile
import unittest
from pathlib import Path

RACE = Path(__file__).resolve().parents[1] / "race"
sys.path.insert(0, str(RACE))
from racelib import config, parsing, prices, report, taskfile, verify  # noqa: E402
from racelib.engine import extract_tar, make_tar, to_mb  # noqa: E402
from racelib.proxy import usage_of  # noqa: E402


class ConfigTests(unittest.TestCase):
    BASE = Path("/x")

    def test_minimal(self):
        cfg = config.parse({"race": {"task": "t.md", "architect": "a", "executor": "b"}}, self.BASE)
        self.assertEqual([(p.name, p.architect, p.executor) for p in cfg.pairs], [("main", "a", "b")])
        self.assertEqual(cfg.runtimes, ["rex", "claude", "goose"])
        self.assertEqual((cfg.time_cap_min, cfg.max_rejects, cfg.engine), (180, 2, "auto"))
        self.assertEqual(cfg.task, self.BASE / "t.md")

    def test_extra_pairs(self):
        data = {"race": {"task": "t.md", "architect": "a", "executor": "b"},
                "pair": [{"name": "two", "architect": "c", "executor": "d"}, {"architect": "e", "executor": "f"}]}
        self.assertEqual([p.name for p in config.parse(data, self.BASE).pairs], ["main", "two", "p2"])

    def test_pairs_only(self):
        data = {"race": {"task": "t.md"}, "pair": [{"architect": "c", "executor": "d"}]}
        self.assertEqual(config.parse(data, self.BASE).pairs[0].name, "p1")

    def test_errors(self):
        bad = [{}, {"race": {}}, {"race": {"task": "t"}},
               {"race": {"task": "t", "architect": "a"}},
               {"race": {"task": "t", "architect": "a", "executor": "b", "runtimes": ["nope"]}},
               {"race": {"task": "t", "architect": "a", "executor": "b", "engine": "lxc"}},
               {"race": {"task": "t", "architect": "a", "executor": "b", "time_cap_min": 0}},
               {"race": {"task": "t", "architect": "a", "executor": "b", "kiko_url": "127.0.0.1"}},
               {"race": {"task": "t", "architect": "a", "executor": "b"},
                "pair": [{"name": "main", "architect": "c", "executor": "d"}]}]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(config.ConfigError):
                config.parse(data, self.BASE)

    def test_zero_rejects_allowed(self):
        cfg = config.parse({"race": {"task": "t", "architect": "a", "executor": "b", "max_rejects": 0}}, self.BASE)
        self.assertEqual(cfg.max_rejects, 0)

    def test_example_file_loads(self):
        cfg = config.load(RACE / "race.example.toml")
        self.assertEqual(cfg.kiko_url, "http://127.0.0.1:4000")
        self.assertTrue(cfg.task.is_file())


class PriceTests(unittest.TestCase):
    def test_shipped_file(self):
        table = prices.load_prices()
        for name in ("opus-5-5", "sonnet-5-5", "opus-4-7", "sonnet-4-6", "nemotron-ultra", "nemotron-super"):
            self.assertIsNotNone(prices.price_of(name, table), name)
        self.assertIsNotNone(prices.price_of("claude-opus-5-5", table))
        self.assertEqual(prices.price_of("opus-5-5", table)["input"], 4.0)

    def test_fill_in_slots_have_no_price(self):
        table = prices.load_prices()
        self.assertIsNone(prices.price_of("gemini-3-pro", table))
        self.assertIsNone(prices.price_of("gpt-5", table))
        self.assertIn("gemini", table)
        self.assertIn("fill in", table["gpt"]["note"])

    def test_every_price_has_source_and_date(self):
        for name, row in prices.load_prices().items():
            if row.get("input") is not None:
                self.assertTrue(row.get("source", "").startswith("https://"), name)
                self.assertEqual(row.get("checked"), "2026-12-01", name)

    def test_sum_and_cost(self):
        usage = [
            {"model": "sonnet-5-5", "role": "executor",
             "usage": {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 500_000}},
            {"model": "nemotron-super", "role": "executor",
             "usage": {"prompt_tokens": 2000, "completion_tokens": 100, "cached_tokens": 1000}},
            {"model": "gemini-x", "role": "architect", "usage": {"prompt_tokens": 5, "completion_tokens": 5}},
        ]
        out = prices.sum_tokens(usage)
        self.assertEqual(out["by_model"]["sonnet-5-5"]["cost_usd"], round(2.0 + 1.0 + 0.05, 4))
        nem = out["by_model"]["nemotron-super"]
        self.assertEqual((nem["input"], nem["cache_read"], nem["output"]), (1000, 1000, 100))
        self.assertIsNone(out["by_model"]["gemini-x"]["cost_usd"])
        self.assertIsNone(out["cost_usd"])
        self.assertEqual(out["by_role"]["executor"]["requests"], 2)

    def test_missing_price_file(self):
        self.assertEqual(prices.load_prices(Path("/nonexistent/prices.toml")), {})


class TaskAndParsingTests(unittest.TestCase):
    def test_front_matter(self):
        task = taskfile.parse('---\ntest = "run it"\nmin_tests = 3\n---\n# Title\nbody\n')
        self.assertEqual((task.test, task.min_tests, task.body), ("run it", 3, "# Title\nbody\n"))

    def test_no_front_matter(self):
        task = taskfile.parse("# Title\n")
        self.assertEqual((task.test, task.body), ("", "# Title\n"))

    def test_shipped_tasks(self):
        big = taskfile.load(RACE / "tasks" / "ip-inventory.md")
        self.assertIn("manage.py", big.test)
        self.assertEqual(big.min_tests, 15)
        self.assertNotIn("race", big.body.lower().replace("trace", ""))
        self.assertIn("IpInventoryApi", (RACE / "tasks" / "ip-inventory.md").read_text(encoding="utf-8"))
        self.assertTrue(taskfile.load(RACE / "tasks" / "smoke.md").test)

    def test_plan_review_final(self):
        steps = parsing.parse_plan("## Step 1: a\nx\nDone when: y\n## Step 2: b\nz")
        self.assertEqual([n for n, _ in steps], [1, 2])
        self.assertEqual(parsing.parse_review("ACCEPT\nok", ""), ("ACCEPT", ""))
        self.assertEqual(parsing.parse_review("REJECT: no tests", ""), ("REJECT", "no tests"))
        self.assertEqual(parsing.parse_review("", "VERDICT: ACCEPT")[0], "ACCEPT")
        self.assertEqual(parsing.parse_review("", "nothing")[0], "REJECT")
        self.assertEqual(parsing.parse_final("NOT DONE\n- x", ""), "NOT DONE")
        self.assertEqual(parsing.parse_final("", "FINAL: DONE"), "DONE")
        self.assertEqual(parsing.parse_final("", ""), "NO VERDICT")

    def test_answer_text(self):
        self.assertEqual(parsing.answer_text("claude", 'noise\n{"result": "hi"}'), "hi")
        self.assertEqual(parsing.answer_text("rex", '{"response": "yo"}'), "yo")
        self.assertEqual(parsing.answer_text("goose", "banner goose is ready\nanswer"), "answer")

    def test_prompts_are_blind(self):
        from racelib import prompts
        text = " ".join(v for k, v in vars(prompts).items() if k.startswith(("P_", "ENV"))).lower()
        for word in ("race", "compar", "measure", "benchmark", "faster", "deadline"):
            self.assertNotIn(word, text)

    def test_usage_of_json_and_stream(self):
        self.assertEqual(usage_of(b'{"usage": {"prompt_tokens": 7, "completion_tokens": 2}}'),
                         {"prompt_tokens": 7, "completion_tokens": 2})
        stream = b'data: {"usage":{"input_tokens":5,"output_tokens":1}}\ndata: {"usage":{"output_tokens":9}}\n'
        self.assertEqual(usage_of(stream), {"input_tokens": 5, "output_tokens": 9})


class ScanTests(unittest.TestCase):
    def test_judge(self):
        task = taskfile.Task(body="", test="t", count_regex=r"Ran (\d+) tests?", min_tests=15)
        self.assertTrue(verify.judge(task, 0, "Ran 20 tests in 1s\nOK")["passed"])
        self.assertEqual(verify.judge(task, 0, "Ran 20 tests")["tests"], 20)
        self.assertFalse(verify.judge(task, 0, "Ran 3 tests")["passed"])
        self.assertFalse(verify.judge(task, 1, "Ran 20 tests")["passed"])
        self.assertFalse(verify.judge(task, 0, "no count")["passed"])
        self.assertTrue(verify.judge(taskfile.Task(body="", test="t"), 0, "")["passed"])

    def test_is_test_path(self):
        for yes in ("tests/a.py", "app/test_x.py", "app/x_test.py", "app/tests.py"):
            self.assertTrue(verify.is_test_path(yes), yes)
        for no in ("app/views.py", "docs/TESTING.md", "latest.py"):
            self.assertFalse(verify.is_test_path(no), no)

    def test_scan_commits(self):
        history = [
            {"subject": "call 02 executor step1-try1", "role": "executor", "files": [("A", "tests.py"), ("A", "a.py")],
             "num": {}},
            {"subject": "call 04 executor step2-try1", "role": "executor", "files": [("M", "tests.py")],
             "num": {"tests.py": (1, 12)}},
            {"subject": "call 05 architect step2-review1", "role": "architect",
             "files": [("A", "reviews/r.md"), ("M", "a.py"), ("A", "x/__pycache__/a.pyc")], "num": {}},
            {"subject": "call 06 executor step3-try1", "role": "executor", "files": [("D", "tests.py")], "num": {}},
        ]
        found = " | ".join(verify.scan_commits(history))
        self.assertIn("edited, 12 lines removed", found)
        self.assertIn("architect changed a.py", found)
        self.assertIn("test file deleted: tests.py", found)
        self.assertNotIn("pycache", found)
        self.assertNotIn("reviews/r.md", found)

    def test_scan_secrets_never_prints_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "a.py").write_text('KEY = "x"\napi_key = "abcdefghijklmnopqrstuvwxyz"\n'
                                      "SECRET_KEY = 'django-insecure-abcdefghijklmnopqrstu'\n", encoding="utf-8")
            (app / "b.txt").write_text("sk-abcdefghijklmnopqrstuvwxyz0123\nsk-dummy-key-abcdefghijklmnop\n",
                                       encoding="utf-8")
            found = verify.scan_secrets(app)
        self.assertEqual(len(found), 2)
        self.assertTrue(all("abcdefghij" not in f for f in found))
        self.assertIn("a.py:2", found[0])

    def test_tar_roundtrip_and_mb(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "src", Path(tmp) / "dst"
            (src / ".venv").mkdir(parents=True)
            (src / "a.txt").write_text("hi", encoding="utf-8")
            (src / ".venv" / "x").write_text("no", encoding="utf-8")
            extract_tar(make_tar(src), dst)
            self.assertEqual((dst / "a.txt").read_text(encoding="utf-8"), "hi")
            self.assertFalse((dst / ".venv").exists())
        self.assertEqual(to_mb("512KiB / 7GiB"), 0.5)
        self.assertEqual(to_mb("2GiB / 7GiB"), 2048)


class ReportTests(unittest.TestCase):
    RESULT = {
        "run": "rex-main", "runtime": "rex", "pair": "main", "architect": "opus-5-5", "executor": "sonnet-5-5",
        "verdict": "DONE", "wall_time_s": 3725.4, "calls": 9, "peak_mem_mb": 412.3, "plan_steps": 2,
        "steps_accepted": 1, "total_rejects": 1, "model_requests": 40, "http_errors": 0,
        "steps": [{"n": 1, "status": "accepted", "attempts": 2, "accepts": 1, "rejects": 1,
                   "reject_reasons": ["no tests | at all"]}, {"n": 2, "status": "gave_up", "attempts": 3,
                                                               "accepts": 0, "rejects": 2, "reject_reasons": []}],
        "tokens": {"cost_usd": 1.5, "by_model": {"opus-5-5": {"requests": 4, "input": 1000, "output": 200,
                                                              "cache_read": 50, "cache_write": 5, "cost_usd": 1.5}},
                   "by_role": {"architect": {"requests": 4, "input": 1000, "output": 200, "cache_read": 50,
                                             "cache_write": 5}}},
        "model_side": {"runtime_errors": [], "call_timeouts": 1},
        "harness_side": {"failures": [{"call": 3, "kind": "exec1.1", "error": "container stopped"}], "lost_secs": 5},
    }

    def test_build_and_write(self):
        checks = {"rex-main": {"ran": True, "passed": False, "tests": 12, "reasons": ["12 tests, task asks 15"]}}
        suspects = {"rex-main": ["test file deleted: tests.py (call 06)"]}
        doc = report.build_report([self.RESULT], checks, suspects, "ip-inventory.md")
        md = doc.markdown()
        for needle in ("rex-main", "main: opus-5-5 / sonnet-5-5", "DONE", "1h02m05s", "$1.50",
                       "FAIL (12 tests)", "test file deleted", "container stopped", "1,055 / 200", "412 MB",
                       "no tests \\| at all", "ip-inventory.md", "Sources"):
            self.assertIn(needle, md)
        with tempfile.TemporaryDirectory() as tmp:
            paths = report.write_report(Path(tmp), doc)
            self.assertEqual([p.name for p in paths], ["REPORT.md", "REPORT.html"])
            page = paths[1].read_text(encoding="utf-8")
        self.assertIn("<table>", page)
        self.assertNotIn("http://", page.replace("&lt;", ""))
        self.assertNotIn("<script", page)
        self.assertNotIn("src=", page)

    def test_unknown_cost_and_unchecked(self):
        res = dict(self.RESULT, tokens={"cost_usd": None, "by_model": {}, "by_role": {}})
        md = report.build_report([res], {}, {}).markdown()
        self.assertIn("not checked", md)
        self.assertIn("| - |", md)

    def test_load_results(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "rex-main").mkdir()
            (Path(tmp) / "rex-main" / "RESULT.json").write_text(json.dumps(self.RESULT), encoding="utf-8")
            (Path(tmp) / "broken").mkdir()
            (Path(tmp) / "broken" / "RESULT.json").write_text("{", encoding="utf-8")
            self.assertEqual([r["run"] for r in report.load_results(Path(tmp))], ["rex-main"])


if __name__ == "__main__":
    unittest.main()
