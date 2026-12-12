import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from round_dilution import ModelError, compare, model_round  # noqa: E402

CAP = {"holders": [{"name": "Founder A", "shares": 6_000_000},
                   {"name": "Founder B", "shares": 4_000_000}]}


def pct(result, name):
    return next(r["pct_after"] for r in result["rows"] if r["name"] == name)


class RoundMath(unittest.TestCase):
    def test_simple_round_no_pool(self):
        r = model_round(CAP, {"pre_money": 8_000_000, "investment": 2_000_000})
        self.assertAlmostEqual(pct(r, "New investors"), 20.0)
        self.assertAlmostEqual(pct(r, "Founder A"), 48.0)
        self.assertAlmostEqual(r["price_per_share"], 0.8)
        self.assertAlmostEqual(r["fully_diluted_after"], 12_500_000)

    def test_pool_shuffle_borne_by_existing(self):
        # 10% post-money pool created pre-money: investors still get 20%,
        # founders drop to 70% total (not 72% as a post-money pool would).
        r = model_round(CAP, {"pre_money": 8_000_000, "investment": 2_000_000,
                              "option_pool_target_pct": 10})
        self.assertAlmostEqual(pct(r, "New investors"), 20.0)
        self.assertAlmostEqual(r["option_pool_pct_after"], 10.0)
        self.assertAlmostEqual(pct(r, "Founder A") + pct(r, "Founder B"), 70.0)

    def test_existing_pool_counts_toward_target(self):
        cap = dict(CAP, option_pool_shares=1_000_000)
        r = model_round(cap, {"pre_money": 8_000_000, "investment": 2_000_000,
                              "option_pool_target_pct": 10})
        self.assertAlmostEqual(r["option_pool_pct_after"], 10.0)
        self.assertGreaterEqual(r["new_pool_shares"], 0)

    def test_pool_target_below_existing_rejected(self):
        cap = dict(CAP, option_pool_shares=5_000_000)
        with self.assertRaises(ModelError):
            model_round(cap, {"pre_money": 8_000_000, "investment": 2_000_000,
                              "option_pool_target_pct": 10})

    def test_multiple_investors_split_pro_rata(self):
        r = model_round(CAP, {"pre_money": 9_000_000, "investors": [
            {"name": "Lead", "amount": 750_000},
            {"name": "Angel", "amount": 250_000}]})
        self.assertAlmostEqual(pct(r, "Lead"), 7.5)
        self.assertAlmostEqual(pct(r, "Angel"), 2.5)

    def test_post_money_safe_cap(self):
        r = model_round(CAP, {"pre_money": 10_000_000, "investment": 2_500_000,
                              "safes": [{"name": "SAFE 1", "amount": 500_000,
                                         "cap": 5_000_000}]})
        self.assertAlmostEqual(pct(r, "SAFE 1"), 10.0)
        self.assertAlmostEqual(pct(r, "New investors"), 20.0)

    def test_discount_safe(self):
        # 20% discount: fraction = 0.5M / (12.5M * 0.8) = 5%
        r = model_round(CAP, {"pre_money": 10_000_000, "investment": 2_500_000,
                              "safes": [{"name": "SAFE 1", "amount": 500_000,
                                         "discount_pct": 20}]})
        self.assertAlmostEqual(pct(r, "SAFE 1"), 5.0)

    def test_safe_takes_better_of_cap_and_discount(self):
        r = model_round(CAP, {"pre_money": 10_000_000, "investment": 2_500_000,
                              "safes": [{"name": "SAFE 1", "amount": 500_000,
                                         "cap": 5_000_000,
                                         "discount_pct": 20}]})
        self.assertAlmostEqual(pct(r, "SAFE 1"), 10.0)

    def test_rows_sum_to_100(self):
        cap = dict(CAP, option_pool_shares=500_000)
        r = model_round(cap, {"pre_money": 8_000_000, "investment": 2_000_000,
                              "option_pool_target_pct": 15,
                              "safes": [{"name": "S", "amount": 250_000,
                                         "cap": 6_000_000}]})
        self.assertAlmostEqual(sum(x["pct_after"] for x in r["rows"]), 100.0)

    def test_price_consistent_with_pre_money(self):
        r = model_round(CAP, {"pre_money": 8_000_000, "investment": 2_000_000,
                              "option_pool_target_pct": 10})
        fd_pre = r["fully_diluted_after"] - 2_000_000 / r["price_per_share"]
        self.assertAlmostEqual(fd_pre * r["price_per_share"], 8_000_000)


class Validation(unittest.TestCase):
    def test_rejects_nonpositive_pre_money(self):
        with self.assertRaises(ModelError):
            model_round(CAP, {"pre_money": 0, "investment": 1})

    def test_rejects_duplicate_holder(self):
        cap = {"holders": [{"name": "A", "shares": 1},
                           {"name": "A", "shares": 2}]}
        with self.assertRaises(ModelError):
            model_round(cap, {"pre_money": 1, "investment": 1})

    def test_rejects_safe_without_terms(self):
        with self.assertRaises(ModelError):
            model_round(CAP, {"pre_money": 1_000_000, "investment": 100_000,
                              "safes": [{"name": "S", "amount": 10_000}]})

    def test_rejects_impossible_fractions(self):
        with self.assertRaises(ModelError):
            model_round(CAP, {"pre_money": 1_000_000, "investment": 9_000_000,
                              "option_pool_target_pct": 50})

    def test_compare_caps_at_five(self):
        scenarios = [{"name": str(i), "pre_money": 8_000_000,
                      "investment": 2_000_000} for i in range(6)]
        with self.assertRaises(ModelError):
            compare(CAP, scenarios)

    def test_compare_five_ok(self):
        scenarios = [{"name": f"${8+i}M pre", "pre_money": (8 + i) * 1_000_000,
                      "investment": 2_000_000} for i in range(5)]
        results = compare(CAP, scenarios)
        self.assertEqual(len(results), 5)
        # Higher pre-money -> founders keep more.
        self.assertLess(pct(results[0], "Founder A"),
                        pct(results[-1], "Founder A"))


class Cli(unittest.TestCase):
    def run_cli(self, payload, *extra):
        with tempfile.NamedTemporaryFile("w", suffix=".json",
                                         delete=False) as fh:
            json.dump(payload, fh)
            path = fh.name
        try:
            return subprocess.run(
                [sys.executable,
                 os.path.join(os.path.dirname(__file__), "..",
                              "round_dilution.py"), path, *extra],
                capture_output=True, text=True)
        finally:
            os.unlink(path)

    def test_cli_table_and_json(self):
        payload = {"cap_table": CAP,
                   "scenario": {"pre_money": 8_000_000,
                                "investment": 2_000_000,
                                "option_pool_target_pct": 10}}
        out = self.run_cli(payload)
        self.assertEqual(out.returncode, 0)
        self.assertIn("Founder A", out.stdout)
        out = self.run_cli(payload, "--json")
        self.assertEqual(out.returncode, 0)
        self.assertAlmostEqual(json.loads(out.stdout)[0]["post_money"],
                               10_000_000)

    def test_cli_bad_input_exit_2(self):
        out = self.run_cli({"cap_table": CAP, "scenario": {"pre_money": -1}})
        self.assertEqual(out.returncode, 2)


if __name__ == "__main__":
    unittest.main()
