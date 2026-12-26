"""
Regression tests for the Korean Stock Analyzer pipeline (stdlib unittest; also runs under pytest).

    cd korean-stock-analyzer
    python -m unittest discover -s tests -v

What these protect
  * tests/golden/*.json : snapshots of 13 companies' valuation_metrics.json taken BEFORE any refactor.
      - every snapshot must satisfy the SSOT invariants (validate_report.check_ssot)
      - the key schema must not shrink (refactors may add keys, never drop)
  * pure engine functions are pinned with fixed inputs, so a refactor that silently changes
    S-Curve / bottleneck / shareholder-return math fails here.
Offline only - no DART / Naver calls.
"""
import glob
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import validate_report as vr  # noqa: E402
import ssot_common  # noqa: E402

GOLDEN = sorted(p for p in glob.glob(os.path.join(HERE, "golden", "*.json")))

REQUIRED_TOP_KEYS = {
    "version", "generated_at", "stock_code", "corp_name", "anchor_price", "primary_metric", "bench", "sotp",
    "step1_2_bottleneck", "step1_8_k_return", "regime", "section8", "section2", "section3",
    "cyclical_guard", "risk_causal_chain", "section4", "reverse_dcf", "canonical_html_tag",
}
REQUIRED_S3_KEYS = {"base_auto", "bull_auto", "bear_auto", "base_auto_a", "bull_auto_a", "tp1_price",
                    "tp1_price_a", "base_mult_a", "bull_mult_a", "implied_op_base_a_eok", "red_team_capa_verdict"}
REQUIRED_S4_KEYS = {"buy1", "buy2", "buy3", "avg_buy_price", "init_stop_pin", "poc_low"}


def _load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


class GoldenSnapshots(unittest.TestCase):
    def test_golden_files_exist(self):
        self.assertGreaterEqual(len(GOLDEN), 13, "golden snapshots missing")

    def test_ssot_invariants_hold(self):
        for p in GOLDEN:
            with self.subTest(company=os.path.basename(p)):
                res = vr.Result(os.path.basename(p))
                vr.check_ssot(_load(p), res)
                self.assertEqual(res.errors, [], res.errors)

    def test_schema_not_shrunk(self):
        for p in GOLDEN:
            d = _load(p)
            with self.subTest(company=os.path.basename(p)):
                self.assertTrue(REQUIRED_TOP_KEYS <= set(d), REQUIRED_TOP_KEYS - set(d))
                self.assertTrue(REQUIRED_S3_KEYS <= set(d["section3"]), REQUIRED_S3_KEYS - set(d["section3"]))
                self.assertTrue(REQUIRED_S4_KEYS <= set(d["section4"]), REQUIRED_S4_KEYS - set(d["section4"]))

    def test_diff_tool_detects_change_and_ignores_timestamp(self):
        d = _load(GOLDEN[0])
        with tempfile.TemporaryDirectory() as td:
            a, b = os.path.join(td, "a.json"), os.path.join(td, "b.json")
            json.dump(d, open(a, "w", encoding="utf-8"))
            d2 = json.loads(json.dumps(d))
            d2["generated_at"] = "2099-01-01 00:00:00"
            json.dump(d2, open(b, "w", encoding="utf-8"))
            self.assertEqual(vr.diff_json(a, b), [])
            d2["section3"]["base_auto_a"] += 10
            json.dump(d2, open(b, "w", encoding="utf-8"))
            self.assertEqual([k for k, _, _ in vr.diff_json(a, b)], ["section3.base_auto_a"])


class ValidatorCatchesBreakage(unittest.TestCase):
    """The validator itself must fail when a known invariant is violated."""

    def setUp(self):
        self.d = _load(GOLDEN[0])

    def _errs(self, d):
        r = vr.Result("x")
        vr.check_ssot(d, r)
        return r.errors

    def test_clean_passes(self):
        self.assertEqual(self._errs(self.d), [])

    def test_safety_pin_above_buy_fails(self):
        self.d["section4"]["init_stop_pin"] = self.d["section4"]["buy1"] + 1
        self.assertTrue(any("safety pin" in e for e in self._errs(self.d)))

    def test_buy_above_tp1_fails(self):
        self.d["section4"]["is_overvalued"] = False
        self.d["section4"]["is_track2"] = False
        self.d["section4"]["buy3"] = self.d["section3"]["tp1_price"] + 1
        self.assertTrue(any("tp1_price" in e for e in self._errs(self.d)))

    def test_cap_violation_fails(self):
        self.d["section3"]["base_mult_a"] = 1.5
        self.assertTrue(any("cap" in e for e in self._errs(self.d)))

    def test_html_tag_drift_fails(self):
        self.d["section3"]["base_auto_a"] += 1000
        self.assertTrue(any("data-base-a" in e for e in self._errs(self.d)))

    def test_price_anchor_drift_fails(self):
        self.d["reverse_dcf"]["price"] = self.d["anchor_price"] + 100
        self.assertTrue(any("anchor" in e for e in self._errs(self.d)))

    def test_missing_kill_switch_fails(self):
        self.d["section2"]["kill_switch_guide"] = ""
        self.assertTrue(any("kill_switch_guide" in e for e in self._errs(self.d)))

    def test_validator_catches_phase1_phase2_anchor_drift(self):
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "테스트기업")
            os.makedirs(os.path.join(comp, "2_Translated_DB"), exist_ok=True)
            os.makedirs(os.path.join(comp, "3_Final_Reports"), exist_ok=True)
            os.makedirs(os.path.join(comp, "Weekly_Trend"), exist_ok=True)
            d = json.loads(json.dumps(self.d))
            d["anchor_price"] = 170000
            d["reverse_dcf"]["price"] = 170000
            d["canonical_html_tag"] = vr.re.sub(r'data-price="[^"]*"', 'data-price="170000"', d["canonical_html_tag"])
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            with open(os.path.join(comp, "3_Final_Reports", "Phase1_Report.md"), "w", encoding="utf-8") as f:
                f.write("- **단일 기준 주가(Single Price Anchor)**: **`170,400원`**\nStep 1.2 Step 1.5 Step 1.8 Step 2.0 Step 3.5\n")
            with open(os.path.join(comp, "3_Final_Reports", "Phase2_Story.md"), "w", encoding="utf-8") as f:
                f.write("> **[파이프라인 SSOT 단일 기준 주가]**: **`173,600원`**\n")
            with open(os.path.join(comp, "3_Final_Reports", "Phase3_DCF.md"), "w", encoding="utf-8") as f:
                f.write("레드팀 안전핀\n")
            res = vr.validate_company(comp)
            self.assertTrue(any("Phase1_Report.md" in e and "170,400" in e for e in res.errors), res.errors)
            self.assertTrue(any("Phase2_Story.md" in e and "173,600" in e for e in res.errors), res.errors)

    def test_patch_ssot_updates_h2_phase1_and_phase2_anchor(self):
        import ksa_orchestrator as ko
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "테스트기업")
            os.makedirs(os.path.join(comp, "2_Translated_DB"), exist_ok=True)
            os.makedirs(os.path.join(comp, "3_Final_Reports"), exist_ok=True)
            os.makedirs(os.path.join(comp, "Weekly_Trend"), exist_ok=True)
            d = json.loads(json.dumps(self.d))
            d["anchor_price"] = 170000
            d["reverse_dcf"]["price"] = 170000
            d["canonical_html_tag"] = vr.re.sub(r'data-price="[^"]*"', 'data-price="170000"', d["canonical_html_tag"])
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            # Simulate repeated prep overwriting prev_valuation_metrics.json with identical anchor_price
            with open(os.path.join(comp, "2_Translated_DB", "prev_valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            with open(os.path.join(comp, "2_Translated_DB", "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write(
                    "### 📌 [코드 자동 생성 1] SOTP 장부 분해\n"
                    "| 항목 | 수치 |\n| :--- | :--- |\n| **단일 기준 주가 (Anchor Price)** | **`170,000원`** |\n"
                )
            with open(os.path.join(comp, "3_Final_Reports", "Phase1_Report.md"), "w", encoding="utf-8") as f:
                f.write(
                    "- **단일 기준 주가(Single Price Anchor)**: **`170,400원`**\n\n"
                    "## 📌 [코드 자동 생성 1] SOTP 장부 분해\n"
                    "| 항목 | 수치 |\n| :--- | :--- |\n| **단일 기준 주가 (Anchor Price)** | **`170,400원`** |\n\n"
                    "---\nStep 1.2 Step 1.5 Step 1.8 Step 2.0 Step 3.5\n"
                )
            with open(os.path.join(comp, "3_Final_Reports", "Phase2_Story.md"), "w", encoding="utf-8") as f:
                f.write(
                    "> **[파이프라인 SSOT 단일 기준 주가]**: **`173,600원`** (`2026-11-13`)\n"
                    "현재 주가 173,600원은 납입가(204,500원) 대비 할인 상태.\n"
                    '<div id="dcf-calculator-root" data-price="173600" data-bear="100"></div>\n'
                )
            s3, s4 = d["section3"], d["section4"]
            with open(os.path.join(comp, "3_Final_Reports", "Phase3_DCF.md"), "w", encoding="utf-8") as f:
                f.write(
                    f"> **단일 기준 주가 (Anchor Price)**: **`170,000원`**\n"
                    f"레드팀 안전핀 {s4['buy1']:,} {s4['buy2']:,} {s4['buy3']:,} {s4['init_stop_pin']:,} {s3['base_auto_a']:,} {s3['tp1_price']:,}\n"
                    '<div id="dcf-calculator-root" data-price="173600"></div>\n'
                )
            with open(os.path.join(comp, "Weekly_Trend", "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write("| 가설 ID | 핵심 | QoQ | 근거 | 반증 Kill-Switch | 판정 |\n| --- | --- | --- | --- | --- | --- |\n| H1 | t | q | f | k | ok |\n")
            ko.patch_ssot_into_reports(comp)
            res = vr.validate_company(comp)
            self.assertEqual(res.errors, [], res.errors)
            with open(os.path.join(comp, "3_Final_Reports", "Phase2_Story.md"), encoding="utf-8") as f:
                p2 = f.read()
            self.assertIn("170,000원", p2)
            self.assertIn("204,500원", p2)  # historical issue price must stay untouched
            self.assertNotIn("173,600원", p2)

    def test_build_ai_prep_digest_excludes_2d(self):
        import ksa_orchestrator as ko
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "TEST")
            os.makedirs(os.path.join(comp, "2_Translated_DB"))
            os.makedirs(os.path.join(comp, "3_Final_Reports"))
            os.makedirs(os.path.join(comp, "Weekly_Trend"))
            auto_path = os.path.join(comp, "2_Translated_DB", "auto_tables.md")
            sample_auto = (
                "### 📌 [코드 자동 생성 2] Phase 3 표\n"
                "| A | B |\n| :--- | :--- |\n| x | y |\n\n"
                "### 📌 [코드 자동 생성 2-D] (참고용) 3요소 종합 평가\n"
                "> 참고\n| 축 | 점수 |\n| :--- | :---: |\n| 실적 | 100점 |\n\n"
                "### 📌 [코드 자동 생성 3] HTML 계산기 직결 태그\n"
                '<div id="dcf-calculator-root" data-price="10000"></div>\n'
            )
            with open(auto_path, "w", encoding="utf-8") as f:
                f.write(sample_auto)
            digest_path = ko.build_ai_prep_digest(comp, "TEST")
            with open(digest_path, encoding="utf-8") as f:
                digest = f.read()
            self.assertIn("코드 자동 생성 2]", digest)
            self.assertIn("코드 자동 생성 3]", digest)
            self.assertNotIn("코드 자동 생성 2-D", digest)
            self.assertNotIn("3요소 종합 평가", digest)
            with open(auto_path, encoding="utf-8") as f:
                self.assertIn("코드 자동 생성 2-D", f.read())


class EngineFunctionsPinned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        cls.bv = bv

    def test_step1_2_golden_inflection_S_grade(self):
        r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "999999", "TEST", {}, scurve_override=True, penetration_pct=12.0,
            bottleneck_grade="S", bottleneck_months=30, capa_util_pct=92.0)
        self.assertIn("Zone A", r["penetration_zone"])
        self.assertEqual(r["bottleneck_grade"], "S")
        self.assertAlmostEqual(r["pen_base_boost"], 0.12)
        self.assertAlmostEqual(r["pen_bull_boost"], 0.16)
        self.assertAlmostEqual(r["total_sc_bn_base_mult"], 1.17)
        self.assertAlmostEqual(r["total_sc_bn_bull_mult"], 1.23)

    def test_step1_2_free_call_option_blocks_penetration_boost(self):
        # When dart_exposure < 30% (Free Call Option), S-Curve penetration boost must be 0.0%
        # even if penetration_pct=12.0 is passed; only core bottleneck moat (+8%/+10% for S/24M+/92% util) may apply.
        r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "999999", "TEST", {}, dart_exposure=10.0, penetration_pct=12.0,
            bottleneck_grade="S", bottleneck_months=30, capa_util_pct=92.0)
        self.assertFalse(r["is_phase2"])
        self.assertEqual(r["pen_base_boost"], 0.0)
        self.assertEqual(r["pen_bull_boost"], 0.0)
        self.assertTrue(r["core_bottleneck_only_mode"])
        self.assertAlmostEqual(r["total_sc_bn_base_mult"], 1.08)
        self.assertAlmostEqual(r["total_sc_bn_bull_mult"], 1.10)

    def test_step1_2_mature_no_bottleneck_gets_no_premium(self):
        r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "999999", "TEST", {}, penetration_pct=50.0, bottleneck_grade="C", bottleneck_months=0,
            capa_util_pct=60.0)
        self.assertIn("Zone D", r["penetration_zone"])
        self.assertAlmostEqual(r["total_sc_bn_base_mult"], 1.0)
        self.assertAlmostEqual(r["total_sc_bn_bull_mult"], 1.0)
        self.assertFalse(r["scurve_sell_triggered"])

    def test_step1_2_scurve_sell_signals_strip_premium_and_derate(self):
        # Even if penetration_pct=12.0 (Zone A) and bottleneck_grade="S", a confirmed sell signal
        # must strip 100% of S-Curve upside and apply bounded de-rating (< 1.00x).
        r1 = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "999999", "TEST", {}, penetration_pct=12.0, bottleneck_grade="S", bottleneck_months=24,
            capa_util_pct=90.0, shortage_easing=True)
        self.assertTrue(r1["scurve_sell_triggered"])
        self.assertEqual(r1["pen_base_boost"], 0.0)
        self.assertEqual(r1["pen_bull_boost"], 0.0)
        self.assertAlmostEqual(r1["total_sc_bn_base_mult"], 0.94)
        self.assertAlmostEqual(r1["total_sc_bn_bull_mult"], 0.92)
        self.assertAlmostEqual(r1["peg_factor"], 0.65)

        # Compound 3 signals must be bounded by the -15% / -18% floor cap (0.85x / 0.82x)
        r3 = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "999999", "TEST", {}, penetration_pct=30.0, bottleneck_grade="A",
            shortage_easing=True, slope_decel=True, policy_headwind=True)
        self.assertTrue(r3["scurve_sell_triggered"])
        self.assertAlmostEqual(r3["total_sc_bn_base_mult"], 0.85)
        self.assertAlmostEqual(r3["total_sc_bn_bull_mult"], 0.82)

    def test_step1_8_payout_and_treasury(self):
        r = self.bv.compute_step1_8_k_market_shareholder_return(
            "999999", {"div_yield": 3.0, "eps": 1000.0, "dps": 500.0, "close": 10000.0}, {},
            10000000, 10500000, payout_ratio=50.0)
        self.assertEqual(r["payout_ratio_pct"], 50.0)
        self.assertEqual(r["treasury_shares"], 500000)
        self.assertAlmostEqual(r["treasury_ratio_pct"], 4.76)
        self.assertFalse(r["buyback_cliff_warn"])
        self.assertAlmostEqual(r["kgov_mult"], 1.0)

        # Related-party tunneling (>= 500 eok -> -4%) + buyback cliff (-2%) must auto-discount kgov_mult
        r_pen = self.bv.compute_step1_8_k_market_shareholder_return(
            "999999", {"div_yield": 3.0, "eps": 1000.0, "dps": 500.0, "close": 10000.0}, {},
            10000000, 10000000, payout_ratio=30.0, buyback_cliff=True, related_party_eok=600.0)
        self.assertTrue(r_pen["buyback_cliff_warn"])
        self.assertAlmostEqual(r_pen["kgov_mult"], 0.94)

    def test_section4_c_grade_downtrend_blocks_current_price_buy(self):
        import pandas as pd
        import numpy as np
        # Create a clear downtrend weekly & daily series (price dropping from 300,000 to 200,000)
        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.linspace(300000, 200000, 110)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 1.01, "high": prices_w * 1.02,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.full(110, 50000.0)
        })
        dates_d = pd.date_range("2026-06-01", periods=65, freq="B")
        prices_d = np.linspace(250000, 200000, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 1.01, "high": prices_d * 1.015,
            "low": prices_d * 0.985, "close": prices_d, "vol": np.full(65, 10000.0)
        })
        sec2 = {"is_type_b": False, "op_yoy_used": -30.0, "qoq_op_pct": -20.0}
        sec3 = {
            "base_auto": 280000, "base_auto_a": 300000, "bull_auto_a": 350000,
            "tp1_price": 260000, "bear_auto": 150000, "is_low_vol_box": False,
            "is_peak_trap": False, "scurve_sell_triggered": False, "scurve_info": {"is_phase2": True},
        }
        s4 = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3)
        self.assertEqual(s4["w_swing_grade"], "C")
        self.assertTrue(s4["is_downtrend_hold"])
        # All 3 buy steps must be strictly below current price (200,000) to avoid catching a falling knife
        self.assertLess(s4["buy1"], s4["buy2"])
        self.assertLess(s4["buy2"], s4["buy3"])
        self.assertLess(s4["buy3"], 200000)
        self.assertLess(s4["init_stop_pin"], s4["buy1"])

    def test_consistency_fixes_tp1_c_grade_forward_eps_and_rampup_guard(self):
        import pandas as pd
        import numpy as np
        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.linspace(30000, 40000, 110)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 0.99, "high": prices_w * 1.02,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.full(110, 50000.0)
        })
        dates_d = pd.date_range("2026-06-01", periods=65, freq="B")
        prices_d = np.linspace(38000, 40000, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 0.99, "high": prices_d * 1.01,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 10000.0)
        })
        bench = {"bps": 20000.0, "eps": 3000.0, "pbr": 2.0, "stock_name": "TEST"}
        sec2 = {
            "is_type_b": False, "curr_bps_used": 20000.0, "curr_eps_used": 3000.0,
            "mid_cycle_eps": 2000.0, "mid_cycle_roe": 12.0, "curr_roe": 15.0,
            "qoq_op_pct": 25.0, "op_yoy_used": 30.0,
            "per_3y_p20": 7.0, "per_3y_mean": 10.0, "per_3y_p65": 12.0, "per_3y_p90": 16.0,
            "pbr_3y_p20": 1.1, "pbr_3y_mean": 1.5, "pbr_3y_p65": 1.7, "pbr_3y_p90": 2.5,
        }
        sec8 = {"primary_metric": "PBR", "pbr_min": 0.9, "per_min": 5.0, "pbr_dir": 65.0, "per_dir": 65.0}

        # 1) C-grade suspends optimistic forward_eps
        r_c = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d, sec2, 40000,
            forward_eps=6000.0, tech_snap={"w_swing_grade": "C", "w_swing_score": 35, "w_mfi14": 40.0, "w_mfi14_12w_max": 50.0},
            sec8_res=sec8,
        )
        self.assertTrue(r_c["forward_eps_suspended"])
        self.assertEqual(r_c["forward_bps"], 20000.0)

        # 2) Non-overheated ramp-up exemption passes ONLY when ev_g <= 12 and MFI < 75
        r_ramp_ok = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d, sec2, 40000,
            tech_snap={"w_swing_grade": "S", "w_swing_score": 82, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=-5.0, sec8_res=sec8,
        )
        self.assertTrue(r_ramp_ok["is_non_overheated_rampup"])
        self.assertFalse(r_ramp_ok["is_peak_trap"])
        # TP1 must respect Base <= TP1 <= Bull and have zero circularity with inflated curr_price
        self.assertLessEqual(r_ramp_ok["base_auto"], r_ramp_ok["tp1_price"])
        self.assertLessEqual(r_ramp_ok["tp1_price"], r_ramp_ok["bull_auto"])
        self.assertLessEqual(r_ramp_ok["base_auto_a"], r_ramp_ok["tp1_price_a"])
        self.assertLessEqual(r_ramp_ok["tp1_price_a"], r_ramp_ok["bull_auto_a"])

        # 3) Overheated MFI (>= 80) or high ev_g (> 12%) blocks the ramp-up exemption -> is_peak_trap = True
        r_ramp_hot_mfi = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d, sec2, 40000,
            tech_snap={"w_swing_grade": "A", "w_swing_score": 75, "w_mfi14": 81.0, "w_mfi14_12w_max": 85.0},
            ev_implied_g=-5.0, sec8_res=sec8,
        )
        self.assertFalse(r_ramp_hot_mfi["is_non_overheated_rampup"])
        self.assertTrue(r_ramp_hot_mfi["is_peak_trap"])

        r_ramp_hot_ev = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d, sec2, 40000,
            tech_snap={"w_swing_grade": "A", "w_swing_score": 75, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=25.0, sec8_res=sec8,
        )
        self.assertFalse(r_ramp_hot_ev["is_non_overheated_rampup"])
        self.assertTrue(r_ramp_hot_ev["is_peak_trap"])

        # 4) Close ev_implied_g=None loophole: stretched PBR (2.0x > 3Y mean 1.5x) MUST NOT pass when ev_implied_g is None
        r_ramp_none_stretched = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d, sec2, 40000,
            tech_snap={"w_swing_grade": "A", "w_swing_score": 75, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=None, sec8_res=sec8,
        )
        self.assertFalse(r_ramp_none_stretched["is_non_overheated_rampup"])
        self.assertTrue(r_ramp_none_stretched["is_peak_trap"])

        # When ev_implied_g is None BUT PBR sits strictly in lower-half 3Y band (1.30x <= 1.50x, band <= 50%), exemption is allowed
        r_ramp_none_cheap = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", dict(bench, pbr=1.3), df_w, df_d, sec2, 26000,
            tech_snap={"w_swing_grade": "A", "w_swing_score": 75, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=None, sec8_res=sec8,
        )
        self.assertTrue(r_ramp_none_cheap["is_non_overheated_rampup"])
        self.assertFalse(r_ramp_none_cheap["is_peak_trap"])

        # 5) Semiconductor Sobujang Dual-Anchor TP1: when tech_tp1_raw < Base (deeply beaten-down stock),
        #    TP1 anchors cleanly at Base (no artificial >Base jump) and exposes pre-Base tech_resist_1 separately.
        dates_d2 = pd.date_range("2026-06-01", periods=65, freq="B")
        prices_d2 = np.linspace(30000, 32000, 65)
        df_d_low = pd.DataFrame({
            "date": dates_d2, "open": prices_d2 * 0.99, "high": prices_d2 * 1.01,
            "low": prices_d2 * 0.98, "close": prices_d2, "vol": np.full(65, 10000.0)
        })
        sec2_hi = dict(sec2, pbr_3y_p65=2.6, pbr_3y_p90=3.4, per_3y_p65=18.0, per_3y_p90=24.0)
        r_pre = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "TEST", bench, df_w, df_d_low, sec2_hi, 32000,
            tech_snap={"w_swing_grade": "B", "w_swing_score": 65, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=-5.0, sec8_res=sec8,
        )
        self.assertTrue(r_pre["has_pre_base_resist"])
        self.assertEqual(r_pre["tp1_price"], r_pre["base_auto"])
        self.assertEqual(r_pre["tp1_price_a"], r_pre["base_auto_a"])
        self.assertLess(r_pre["tech_resist_1"], r_pre["base_auto"])

    def test_3factor_price_equation_eval_regimes(self):
        sotp = {"core_roic_pct": 22.0}
        s12 = {"bottleneck_grade": "A"}
        s18 = {"treasury_ratio_pct": 3.0, "buyback_cliff_warn": False}
        s2_good = {"qoq_op_pct": 50.0, "op_yoy_used": 45.0, "curr_roe": 18.0, "is_type_b": False,
                   "curr_bps_used": 18000.0, "pbr_3y_p20": 1.2, "pbr_3y_p90": 2.8}
        s3_ok = {"scurve_info": {"is_phase2": False}, "scurve_sell_triggered": False}
        s4_good = {"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0, "w_vp_status": "매물벽상단순항(+10점)",
                   "w_close": 40000, "w_ma5": 40000, "w_ma20": 39000, "w_ma60": 37000,
                   "w_macd_hist": 100.0, "w_swing_score": 80, "w_swing_grade": "S"}
        ev_low = {"fcf_eok": 600.0, "implied_g_ev_pct": -5.0}

        pe_gem = self.bv.compute_3factor_price_equation_eval(40000, sotp, s12, s18, s2_good, s3_ok, s4_good, ev_low)
        self.assertGreaterEqual(pe_gem["earnings_score"], 75)
        self.assertGreaterEqual(pe_gem["supply_demand_score"], 75)
        self.assertIn("저평가", pe_gem["regime_verdict"])

        # Base-overvalued holder mode (e.g. GST) avoids conflicting "저평가" headline while keeping bullish holder guidance
        s4_over = dict(s4_good, is_overvalued=True)
        pe_holder = self.bv.compute_3factor_price_equation_eval(
            40000, sotp, s12, s18, s2_good, s3_ok, s4_over, ev_low,
            bench={"investor_flow": {"days": 20, "smart_money_vol_pct": 4.2, "smart_money_net_eok": 120.0,
                                     "foreign_5d_shares": 10000, "organ_5d_shares": 5000,
                                     "foreign_hold_ratio_pct": 25.0, "foreign_hold_chg_pctp": 0.6}},
        )
        self.assertIn("FCF 거품 0%", pe_holder["regime_verdict"])
        self.assertIn("KRX 20일 외인·기관", pe_holder["supply_demand_detail"])
        self.assertGreater(pe_holder["supply_demand_score"], pe_gem["supply_demand_score"])

        s4_hot = dict(s4_good, w_mfi14=83.0, w_mfi14_12w_max=86.0)
        pe_hot = self.bv.compute_3factor_price_equation_eval(40000, sotp, s12, s18, s2_good, s3_ok, s4_hot, ev_low)
        self.assertIn("과열", pe_hot["regime_verdict"])

        # Strong earnings + Grade-C chart gets separated into "수급 눌림 vs 실적 우위형" rather than dual-weak "약화"
        s4_c = dict(s4_good, w_swing_grade="C", w_mfi14=28.0, w_vp_status="매물벽하단저항(-8점)", w_ma5=35000, w_ma60=42000, w_macd_hist=-500.0)
        pe_c = self.bv.compute_3factor_price_equation_eval(40000, sotp, s12, s18, s2_good, s3_ok, s4_c, ev_low)
        self.assertIn("역배열", pe_c["regime_verdict"])
        self.assertIn("실적 우위형", pe_c["regime_verdict"])

        s2_weak = dict(s2_good, qoq_op_pct=-30.0, op_yoy_used=-40.0, curr_roe=5.0)
        pe_ice = self.bv.compute_3factor_price_equation_eval(40000, {"core_roic_pct": 4.0}, s12, s18, s2_weak, s3_ok, s4_c, ev_low)
        self.assertIn("약화 대기형", pe_ice["regime_verdict"])


class DcfNeverClobbersSilently(unittest.TestCase):
    def setUp(self):
        ssot_common.reset_warnings()

    def test_corrupt_ssot_is_backed_up_and_flagged(self):
        import calc_reverse_dcf as dcf
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "valuation_metrics.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("{ this is not json")
            dcf.update_ssot_json(p, {"status": "success", "fcf_eok": 1.0, "norm_fcf_eok": None})
            self.assertTrue(os.path.exists(p + ".corrupt.bak"))
            out = _load(p)
            self.assertEqual(out["data_quality"]["status"], "degraded")

    def test_existing_data_quality_is_preserved(self):
        import calc_reverse_dcf as dcf
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "valuation_metrics.json")
            base = {"data_quality": {"status": "degraded",
                                     "warnings": [{"stage": "x", "severity": "degraded", "detail": "d"}]}}
            with open(p, "w", encoding="utf-8") as f:
                json.dump(base, f)
            dcf.update_ssot_json(p, {"status": "success", "fcf_eok": 1.0, "norm_fcf_eok": None})
            out = _load(p)
            self.assertEqual(out["data_quality"]["status"], "degraded")
            self.assertEqual(out["data_quality"]["warnings"][0]["stage"], "x")


class WarningRegistry(unittest.TestCase):
    def setUp(self):
        ssot_common.reset_warnings()

    def test_status_levels(self):
        self.assertEqual(ssot_common.data_quality_summary()["status"], "ok")
        ssot_common.record_warning("a", "minor")
        self.assertEqual(ssot_common.data_quality_summary()["status"], "warn")
        ssot_common.record_warning("b", "bad", severity="degraded")
        self.assertEqual(ssot_common.data_quality_summary()["status"], "degraded")

    def test_duplicates_collapsed(self):
        ssot_common.record_warning("a", "same")
        ssot_common.record_warning("a", "same")
        self.assertEqual(len(ssot_common.get_warnings()), 1)


class MermaidAndReportHeaderTests(unittest.TestCase):
    def test_sanitize_and_check_mermaid_nested_brackets_and_bare_end(self):
        import generate_html as gh
        import validate_report as vr

        sample = "\n".join([
            "flowchart TD",
            '    O1["수액제 병원 발주"] -->|"판가/원가 압박"| O2["매출총이익률 하락"]',
            '    O2 --> O3["연결 영업이익 급감 (임계치: 분기 영업이익 < 79.9억 원 [QoQ -15%])"]',
            '    M1["초고순도 SiC Ring [점유율 1위]"] -.->|증설 지연| end["종료 (마진 방어)"]',
            "    subgraph SG1[원재료 리스크]",
            "        O3 --> end",
            "    end",
        ])
        fixed = gh.sanitize_mermaid_code(sample)
        self.assertEqual(vr.check_mermaid_syntax(fixed), [])
        self.assertIn('[QoQ -15%]', fixed)
        self.assertNotIn('"])', fixed)
        self.assertIn("end_node", fixed)

    def test_build_html_v5_title_and_validator_catches_broken_html(self):
        import glob
        import generate_html as gh
        import ksa_orchestrator as ko
        import validate_report as vr

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "테스트사")
            db = os.path.join(comp, "2_Translated_DB")
            rpt = os.path.join(comp, "3_Final_Reports")
            wt = os.path.join(comp, "Weekly_Trend")
            os.makedirs(db)
            os.makedirs(rpt)
            os.makedirs(wt)

            golden_files = sorted(
                glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "*.json"))
            )
            self.assertTrue(golden_files, "No golden JSON files found")
            ssot = json.loads(json.dumps(_load(golden_files[0])))
            ssot["version"] = "5.0"
            ssot["generated_at"] = "2026-11-18 20:00:00"
            ssot["corp_name"] = "테스트사"
            with open(os.path.join(db, "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(ssot, f, ensure_ascii=False)
            with open(os.path.join(db, "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write("<!-- AUTO -->\n")

            p1 = os.path.join(rpt, "Phase1_Report.md")
            p2 = os.path.join(rpt, "Phase2_Story.md")
            p3 = os.path.join(rpt, "Phase3_DCF.md")
            with open(p1, "w", encoding="utf-8") as f:
                f.write(
                    f"# 테스트사 Phase 1 (v5.0)\n\n> **단일 기준 주가**: {ssot['anchor_price']:,}원\n\n"
                    "## 1. BM\n## 2. Step 1.2\n## 3. Step 1.5\n## 4. 원가\n## 5. Step 1.8\n"
                    "## 6. Step 3.5\n## 7. 공식\n## 8. Step 2.0\n"
                    '```mermaid\nflowchart TD\nA["시작 [1차]"] --> B["끝 (2차)"]\n```\n'
                )
            with open(p2, "w", encoding="utf-8") as f:
                f.write("# 테스트사 Phase 2 (v5.0)\n\n본문\n")
            with open(p3, "w", encoding="utf-8") as f:
                f.write(
                    f"# 테스트사 Phase 3 (v5.0)\n\n> **작성 기준일**: 2026-10-01 | **단일 기준 주가**: {ssot['anchor_price']:,}원\n\n"
                    f"레드팀 안전핀 {ssot['section3']['base_auto_a']:,}\n{ssot['canonical_html_tag']}\n"
                )
            with open(os.path.join(wt, "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write("| 가설 | 내용 | QoQ | 근거 | Kill-Switch | 상태 |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n")

            # Before patch: missing 분석완료일 should FAIL v5.0 validator
            res_before = vr.validate_company(comp)
            self.assertTrue(any("분석완료일" in e for e in res_before.errors), msg=f"errors={res_before.errors}")

            # Patch completion dates & build HTML
            ko.patch_ssot_into_reports(comp)
            for md_name in ("Phase1_Report.md", "Phase2_Story.md", "Phase3_DCF.md"):
                txt = open(os.path.join(rpt, md_name), encoding="utf-8").read()
                self.assertIn("> **분석완료일**: 2026-11-18", "\n".join(txt.splitlines()[:10]))
            self.assertNotIn("작성 기준일", open(p3, encoding="utf-8").read())

            h1 = os.path.join(rpt, "Phase1_Report.html")
            gh.build_html(p1, h1, explicit_ssot=os.path.join(db, "valuation_metrics.json"))
            html_out = open(h1, encoding="utf-8").read()
            self.assertIn("<title>테스트사 Phase 1 — Stock Analyzer Report (v5.0)</title>", html_out)
            self.assertNotIn("(v4.2)", html_out)

            res_after = vr.validate_company(comp)
            self.assertEqual(res_after.errors, [], msg=f"Unexpected errors: {res_after.errors}")

            # Corrupt HTML Mermaid block directly -> validator must catch it
            corrupt_html = html_out.replace('A[&quot;시작 [1차]&quot;]', 'O3[&quot;\'급감 [QoQ -15%&quot;])&quot;]')
            with open(h1, "w", encoding="utf-8") as f:
                f.write(corrupt_html)
            res_bad = vr.validate_company(comp)
            self.assertTrue(any("HTML syntax error" in e for e in res_bad.errors), msg=f"errors={res_bad.errors}")


class Step18KReturnScorecardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        cls.bv = bv

    def test_step1_8_overrides_and_mezzanine_and_parent_channel(self):
        dart_ts = [
            {"year": 2025, "sales_eok": 2200.0, "op_eok": 360.0, "ni_ctrl_eok": 300.0, "eq_ctrl_eok": 2500.0},
            {"year": 2024, "sales_eok": 2000.0, "op_eok": 340.0, "ni_ctrl_eok": 280.0, "eq_ctrl_eok": 2300.0},
        ]
        bench = {"dps": 550.0, "div_yield": 5.19}
        res_jw = self.bv.compute_step1_8_k_market_shareholder_return(
            "234080", bench, dart_ts, 15484554, 15834554, payout_ratio=29.8, governance_discount=10.0
        )
        self.assertIn("29.8%", res_jw["tax_incentive_status"])
        self.assertNotIn("33%+", res_jw["tax_incentive_status"])
        self.assertAlmostEqual(res_jw["gov_discount_pct"], 10.0, places=2)
        self.assertAlmostEqual(res_jw["kgov_mult"], 0.9000, places=4)
        self.assertTrue(res_jw["is_listed_parent_sales"])
        self.assertIn("정상 영업 유통", res_jw["tunneling_status"])

        res_mezz = self.bv.compute_step1_8_k_market_shareholder_return(
            "999999", bench, dart_ts, 10000000, 10000000, payout_ratio=42.0, mezzanine_eok=120.0, mezzanine_pct=11.0
        )
        self.assertIn("요건1 충족", res_mezz["tax_incentive_status"])
        self.assertAlmostEqual(res_mezz["kgov_mult"], 0.9700, places=4)
        self.assertIn("메자닌 오버행 경보", res_mezz["overhang_status"])

    def test_cmd_prep_inherits_step1_8_gov_discount_and_cliff(self):
        import types
        from unittest import mock
        import ksa_orchestrator as ko

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "상속테스트")
            db = os.path.join(comp, "2_Translated_DB")
            os.makedirs(db)
            ssot_path = os.path.join(db, "valuation_metrics.json")
            with open(ssot_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "stock_code": "234080",
                        "anchor_price": 10590,
                        "step1_8_k_return": {
                            "payout_ratio_pct": 29.8,
                            "tsr_pct": 31.0,
                            "buyback_cliff_warn": True,
                            "mezzanine_eok": 50.0,
                            "mezzanine_pct": 4.2,
                            "related_party_eok": 1525.0,
                            "is_listed_parent_sales": True,
                            "gov_discount_pct": 10.0,
                            "k_gov_note": "상장 모회사 유통 비할인 + 계열사 보증 할인",
                        },
                    },
                    f,
                    ensure_ascii=False,
                )

            args = types.SimpleNamespace(
                corp_name="상속테스트",
                code=None,
                years=10,
                sector_type=None,
                rerating_date=None,
                base_target=None,
                bull_target=None,
                dart_exposure=None,
                forward_eps=None,
                forward_eps_g=None,
                expected_dps=None,
                non_op_assets=None,
                net_debt=None,
                distb_shares=0,
                total_shares=0,
                fcf=None,
                norm_fcf=None,
                s_curve_phase2=False,
                early_ignition=False,
                no_s_curve=False,
                penetration_pct=None,
                second_penetration_pct=None,
                bottleneck_grade=None,
                bottleneck_months=None,
                capa_util_pct=None,
                payout_ratio=None,
                tsr_pct=None,
                buyback_cliff=False,
                mezzanine_eok=None,
                mezzanine_pct=None,
                related_party_eok=None,
                listed_parent_sales=False,
                governance_discount=None,
                gov_note=None,
                anchor_price=None,
                shortage_easing=False,
                slope_decel=False,
                policy_headwind=False,
                clear_sell_signals=False,
                wacc=0.09,
                terminal=0.02,
                skip_pdf=True,
                pdf_dirs=None,
                include_raw_pdfs=False,
                primary_keywords=None,
                keywords=None,
                max_pages=18,
            )

            captured = {}
            def _fake_bt(*a, **kw):
                captured.update(kw)

            with mock.patch.object(ko, "ensure_company_structure", return_value=comp), \
                 mock.patch.object(ko, "ensure_fresh_mystock_excel", return_value={"refreshed": False, "reason": "mocked"}), \
                 mock.patch.object(ko, "run_valuation_backtest", side_effect=_fake_bt), \
                 mock.patch.object(ko, "append_extended_ssot_tables"), \
                 mock.patch.object(ko, "refresh_price_eq_in_ssot"), \
                 mock.patch.object(ko, "build_ai_prep_digest", return_value=""):
                ko.cmd_prep(args)

            self.assertAlmostEqual(captured["governance_discount"], 10.0)
            self.assertTrue(captured["buyback_cliff"])
            self.assertAlmostEqual(captured["tsr_pct"], 31.0)
            self.assertAlmostEqual(captured["mezzanine_eok"], 50.0)
            self.assertAlmostEqual(captured["mezzanine_pct"], 4.2)
            self.assertTrue(captured["listed_parent_sales"])
            self.assertEqual(captured["gov_note"], "상장 모회사 유통 비할인 + 계열사 보증 할인")


class P1SwingAndAutoRefreshTests(unittest.TestCase):
    def test_mfi_72_80_zero_points_and_realtime_obv_trend(self):
        import pandas as pd
        import numpy as np
        import backtest_valuation as bv

        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.linspace(10000, 15000, 110)
        # Rising volume on rising closes -> OBV > OBV_MA4 => UP (+5)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 0.99, "high": prices_w * 1.01,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.linspace(10000, 50000, 110),
        })
        df_d = pd.DataFrame({
            "date": pd.date_range("2026-08-20", periods=40, freq="B"),
            "open": np.full(40, 14900.0), "high": np.full(40, 15100.0),
            "low": np.full(40, 14800.0), "close": np.full(40, 15000.0), "vol": np.full(40, 10000.0),
        })
        snap = bv.compute_technical_snapshot(df_d, df_w, {"op_yoy_used": 0.0, "qoq_op_pct": 0.0})
        self.assertEqual(snap["w_obv_trend"], "UP")

        # Verify MFI in (72, 80] scores 0 pts (not +4!) via a controlled test
        # Construct 14 weeks with ~75% up-money flow -> MFI ~75
        dates_m = pd.date_range("2024-01-05", periods=60, freq="W-FRI")
        p_m = np.full(60, 10000.0)
        v_m = np.full(60, 10000.0)
        for i in range(46, 60):
            if (i - 46) in (2, 7, 12):
                p_m[i] = p_m[i - 1] - 100.0
                v_m[i] = 10000.0
            else:
                p_m[i] = p_m[i - 1] + 100.0
                v_m[i] = 10000.0
        df_wm = pd.DataFrame({
            "date": dates_m, "open": p_m, "high": p_m + 10.0, "low": p_m - 10.0, "close": p_m, "vol": v_m
        })
        snap_m = bv.compute_technical_snapshot(df_d, df_wm, {"op_yoy_used": 0.0, "qoq_op_pct": 0.0, "q_opm_score_kc": 0})
        self.assertTrue(72.0 < snap_m["w_mfi14"] <= 80.0, snap_m["w_mfi14"])
        # Expected score: 50 + ma(12+4+10=26) + vp(15 if 0..12) + mfi(0) + obv(5 if UP else -4) + macd(8) + opm(0)
        obv_exp = 5 if snap_m["w_obv_trend"] == "UP" else (-4 if snap_m["w_obv_trend"] == "DOWN" else 0)
        vp_exp = 15 if 0.0 <= snap_m["w_vp_dist_pct"] <= 12.0 else (10 if 12.0 < snap_m["w_vp_dist_pct"] <= 30.0 else (4 if snap_m["w_vp_dist_pct"] > 30.0 else (6 if snap_m["w_vp_dist_pct"] >= -6.0 else -8)))
        ma_exp = 12 + (4 if snap_m["w_ma60"] >= snap_m["w_ma120"] else 0) + (10 if -3.0 <= snap_m["w_disp20_pct"] <= 12.0 and snap_m["w_close"] >= snap_m["w_ma60"] else (-12 if snap_m["w_disp20_pct"] > 28.0 else 0))
        macd_exp = 8 if (snap_m["w_macd_hist"] > 0 and snap_m["w_macd"] >= snap_m["w_macd_sig"]) else (4 if snap_m["w_macd_hist"] > 0 else (-6 if (snap_m["w_macd_hist"] < 0 and snap_m["w_macd"] < snap_m["w_macd_sig"]) else 0))
        expected_score = max(0, min(100, 50 + ma_exp + vp_exp + obv_exp + macd_exp))
        self.assertEqual(snap_m["w_swing_score"], expected_score)

    def test_kc_drift_d_equals_c_equivalence(self):
        import ksa_orchestrator as ko

        with tempfile.TemporaryDirectory() as td:
            kc_dir = os.path.join(td, "kc", "02_semiconductor", "data")
            os.makedirs(kc_dir)
            with open(os.path.join(kc_dir, "latest_snapshot.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "sector": "02_semiconductor",
                    "display_name": "반도체",
                    "updated_at": "2026-12-20",
                    "stocks": [{"ticker": "083450", "name": "GST", "latest_q": "2026Q3", "swing_score": 28, "swing_grade": "D"}],
                }, f, ensure_ascii=False)
            drift = ko.check_korean_cycle_drift(
                "083450", "GST",
                {"data_quarter": "2026.3Q", "section4": {"w_swing_grade": "C", "w_swing_score": 30}},
                kc_root=os.path.join(td, "kc"),
            )
            self.assertTrue(drift["found"])
            self.assertFalse(drift["quarter_drift"])
            self.assertFalse(drift["grade_drift"])
            self.assertEqual(drift["warning_msg"], "")

    def test_ensure_fresh_mystock_excel_standalone_and_filing_gate(self):
        from datetime import date, datetime
        import ksa_orchestrator as ko

        self.assertEqual(ko.latest_statutory_filing_gate(date(2026, 12, 26)), date(2026, 11, 16))
        self.assertEqual(ko.latest_statutory_filing_gate(date(2026, 5, 16)), date(2026, 5, 16))
        self.assertEqual(ko.latest_statutory_filing_gate(date(2026, 5, 15)), date(2026, 4, 1))
        self.assertEqual(ko.latest_statutory_filing_gate(date(2026, 3, 31)), date(2025, 11, 16))

        with tempfile.TemporaryDirectory() as td:
            # 1) Standalone fallback (no data_processor.py)
            ml_dir = os.path.join(td, "my-list")
            os.makedirs(ml_dir)
            r_std = ko.ensure_fresh_mystock_excel("GST", "083450", my_list_root=ml_dir, today_dt=date(2026, 12, 26))
            self.assertFalse(r_std["refreshed"])
            self.assertEqual(r_std["reason"], "mystock_not_installed")

            # 2) Up-to-date Data.xlsx skips compile
            comp_dir = os.path.join(ml_dir, "GST")
            os.makedirs(comp_dir)
            xlsx = os.path.join(comp_dir, "Data.xlsx")
            open(xlsx, "wb").close()
            with open(os.path.join(td, "data_processor.py"), "w", encoding="utf-8") as f:
                f.write("CALLED = 0\ndef compile_company_data(q, s, e):\n    return 'REFRESHED'\n")
            fresh_ts = datetime(2026, 11, 20, 10, 0).timestamp()
            os.utime(xlsx, (fresh_ts, fresh_ts))
            r_ok = ko.ensure_fresh_mystock_excel("GST", "083450", my_list_root=ml_dir, today_dt=date(2026, 12, 26))
            self.assertFalse(r_ok["refreshed"])
            self.assertEqual(r_ok["reason"], "up_to_date")

            # 3) Stale Data.xlsx triggers compile
            stale_ts = datetime(2026, 11, 10, 10, 0).timestamp()
            os.utime(xlsx, (stale_ts, stale_ts))
            sys.modules.pop("data_processor", None)
            r_ref = ko.ensure_fresh_mystock_excel("GST", "083450", my_list_root=ml_dir, today_dt=date(2026, 12, 26))
            sys.modules.pop("data_processor", None)
            self.assertTrue(r_ref["refreshed"])
            self.assertEqual(r_ref["path"], "REFRESHED")

    def test_reconstruct_from_cache_db_filing_dates_and_tax_rate(self):
        import sqlite3
        import pandas as pd
        import backtest_valuation as bv

        self.assertEqual(bv._get_kr_corp_tax_rate(100_000_000, 2025), 0.09)
        self.assertEqual(bv._get_kr_corp_tax_rate(10_000_000_000, 2025), 0.19)
        self.assertEqual(bv._get_kr_corp_tax_rate(100_000_000_000, 2025), 0.21)
        self.assertEqual(bv._get_kr_corp_tax_rate(500_000_000_000, 2025), 0.24)
        self.assertEqual(bv._get_kr_corp_tax_rate(100_000_000_000, 2022), 0.22)
        self.assertEqual(bv._get_kr_corp_tax_rate(-5, 2025), 0.0)

        with tempfile.TemporaryDirectory() as td:
            db_p = os.path.join(td, "cache.db")
            con = sqlite3.connect(db_p)
            con.execute("CREATE TABLE api_cache (endpoint TEXT, params TEXT, response TEXT)")
            fnltt = {
                "status": "000",
                "list": [
                    {"sj_div": "BS", "account_id": "ifrs-full_Equity", "account_nm": "자본총계", "thstrm_amount": "100000000000"},
                    {"sj_div": "IS", "account_id": "ifrs-full_Revenue", "account_nm": "매출액", "thstrm_amount": "50000000000"},
                    {"sj_div": "IS", "account_id": "dart_OperatingIncomeLoss", "account_nm": "영업이익", "thstrm_amount": "10000000000"},
                    {"sj_div": "IS", "account_id": "ifrs-full_ProfitLoss", "account_nm": "당기순이익", "thstrm_amount": "8000000000"},
                    {"sj_div": "IS", "account_id": "ifrs-full_BasicEarningsLossPerShare", "account_nm": "기본주당순이익", "thstrm_amount": "800"},
                ],
            }
            con.execute(
                "INSERT INTO api_cache VALUES (?, ?, ?)",
                ("/fnlttSinglAcntAll.json", json.dumps({"corp_code": "00112233", "bsns_year": "2024", "reprt_code": "11013", "fs_div": "CFS"}), json.dumps(fnltt)),
            )
            con.execute(
                "INSERT INTO api_cache VALUES (?, ?, ?)",
                ("/fnlttSinglAcntAll.json", json.dumps({"corp_code": "00112233", "bsns_year": "2024", "reprt_code": "11011", "fs_div": "CFS"}), json.dumps(fnltt)),
            )
            con.execute(
                "INSERT INTO api_cache VALUES (?, ?, ?)",
                ("/fnlttSinglAcntAll.json", json.dumps({"corp_code": "00112233", "bsns_year": "2025", "reprt_code": "11013", "fs_div": "CFS"}), json.dumps(fnltt)),
            )
            # Include a price point in 2025-04-10 (BEFORE 1Q statutory filing 2025-05-15) and 2025-06-01 (AFTER)
            prices = [
                {"date": "2025-04-10", "price": 10000},
                {"date": "2025-06-01", "price": 12000},
            ]
            con.execute(
                "INSERT INTO api_cache VALUES (?, ?, ?)",
                ("fdr_prices", "999999_10y_weekly", json.dumps(prices)),
            )
            con.commit()
            con.close()
            res = bv._reconstruct_from_cache_db(db_p, "00112233", "999999", "테스트사")
            self.assertIsNotNone(res)
            s5 = res["sheet5"]
            # On 2025-04-10, 2024 4Q (2025-03-31) MUST be active, NOT 2025 1Q (2025-05-15)
            row_apr = s5[s5["date"] == "2025-04-10"].iloc[0]
            self.assertEqual(str(pd.to_datetime(row_apr["rdate"]).date()), "2025-03-31")
            row_jun = s5[s5["date"] == "2025-06-01"].iloc[0]
            self.assertEqual(str(pd.to_datetime(row_jun["rdate"]).date()), "2025-05-15")


class ScenarioDriverPreservationTests(unittest.TestCase):
    def test_patch_ssot_preserves_ai_drivers_in_auto2_while_updating_numbers(self):
        import ksa_orchestrator as ko

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "테스트사")
            os.makedirs(os.path.join(comp, "2_Translated_DB"))
            os.makedirs(os.path.join(comp, "3_Final_Reports"))
            os.makedirs(os.path.join(comp, "Weekly_Trend"))

            ssot = json.loads(json.dumps(_load(GOLDEN[0])))
            ssot["version"] = "5.1"
            ssot["generated_at"] = "2026-11-20 12:00:00"
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(ssot, f, ensure_ascii=False)

            auto_md = (
                "### 📌 [코드 자동 생성 2] Phase 3 6열 시나리오 밸류에이션 표 (주 지표: PER)\n"
                "| 시나리오 | 확률 (고정) | 핵심 드라이버 가정 (AI 해석 영역) | 적용 멀티플 (코드 산출) | 적정주가 (🛡️대안 B / 🚀대안 A) | 현재가 대비 등락률 (🛡️대안 B / 🚀대안 A) |\n"
                "| :--- | :---: | :--- | :--- | :--- | :--- |\n"
                "| **Bull (호황 상단)** | **25%** | [AI 작성 필수: Bull 구체 서술] | PER 상위 90% (대안A ×1.1500) | 🛡️ **120,000원** / 🚀 **138,000원** | 🛡️ **+20.0%** / 🚀 **+38.0%** |\n"
                "| **Base (기본 적정)** | **50%** | [AI 작성 필수: Base 구체 서술] | PER 상위 65% (대안A ×1.1000) | 🛡️ **100,000원** / 🚀 **110,000원** | 🛡️ **+0.0%** / 🚀 **+10.0%** |\n"
                "| **Bear (하방 지지)** | **25%** | [AI 작성 필수: Bear 구체 서술] | 하방 지지선 (할증 0% 고정) | 🛡️ **75,000원** / 🚀 **75,000원** | 🛡️ **-25.0%** / 🚀 **-25.0%** |\n"
            )
            with open(os.path.join(comp, "2_Translated_DB", "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write(auto_md)

            bull_drv = "HBM4용 핵심 부품 수주 확대 + 가동률 95% 돌파 및 OPM 28% 달성 + 자사주 소각 리레이팅"
            base_drv = "주력 라인 가동률 85%·OPM 24% 안착 + TTM 영업이익 500억 유지 및 배당성향 30% 지속"
            bear_drv = "전방 CapEx 지연으로 가동률 65% 하락 + 분기 영업이익 95억(QoQ -15%) 하회 시 하방 압축"
            p3_md = (
                f"# 테스트사 Phase 3 (v5.1)\n\n> **분석완료일**: 2026-11-20 | **단일 기준 주가**: {ssot['anchor_price']:,}원\n\n"
                "### 📌 [코드 자동 생성 2] Phase 3 6열 시나리오 밸류에이션 표 (주 지표: PER)\n"
                "| 시나리오 | 확률 (고정) | 핵심 드라이버 가정 (AI 해석 영역) | 적용 멀티플 (코드 산출) | 적정주가 (🛡️대안 B / 🚀대안 A) | 현재가 대비 등락률 (🛡️대안 B / 🚀대안 A) |\n"
                "| :--- | :---: | :--- | :--- | :--- | :--- |\n"
                f"| **Bull (호황 상단)** | **25%** | {bull_drv} | PER 상위 90% (대안A ×1.1000) | 🛡️ **110,000원** / 🚀 **121,000원** | 🛡️ **+10.0%** / 🚀 **+21.0%** |\n"
                f"| **Base (기본 적정)** | **50%** | {base_drv} | PER 상위 65% (대안A ×1.0500) | 🛡️ **95,000원** / 🚀 **99,750원** | 🛡️ **-5.0%** / 🚀 **-0.3%** |\n"
                f"| **Bear (하방 지지)** | **25%** | {bear_drv} | 하방 지지선 (할증 0% 고정) | 🛡️ **70,000원** / 🚀 **70,000원** | 🛡️ **-30.0%** / 🚀 **-30.0%** |\n\n"
                "- **확률가중 기대 적정주가**: 커스텀 요약 문단 유지 확인\n\n"
                "---\n레드팀 안전핀\n"
            )
            p3_path = os.path.join(comp, "3_Final_Reports", "Phase3_DCF.md")
            with open(p3_path, "w", encoding="utf-8") as f:
                f.write(p3_md)

            ko.patch_ssot_into_reports(comp)
            patched = open(p3_path, encoding="utf-8").read()
            # AI-written drivers and custom bullet must be preserved
            self.assertIn(bull_drv, patched)
            self.assertIn(base_drv, patched)
            self.assertIn(bear_drv, patched)
            self.assertIn("커스텀 요약 문단 유지 확인", patched)
            # Numeric SSOT columns must be updated
            self.assertIn("138,000원", patched)
            self.assertIn("110,000원", patched)
            self.assertIn("75,000원", patched)
            self.assertNotIn("[AI 작성 필수", patched)

    def test_validator_rejects_ai_driver_placeholders_and_stubs(self):
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "테스트사")
            os.makedirs(os.path.join(comp, "2_Translated_DB"))
            os.makedirs(os.path.join(comp, "3_Final_Reports"))
            os.makedirs(os.path.join(comp, "Weekly_Trend"))

            ssot = json.loads(json.dumps(_load(GOLDEN[0])))
            ssot["version"] = "5.1"
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(ssot, f, ensure_ascii=False)
            with open(os.path.join(comp, "Weekly_Trend", "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write("| 가설 | 내용 | QoQ | 근거 | Kill-Switch | 판정 |\n| --- | --- | --- | --- | --- | --- |\n")

            p3_path = os.path.join(comp, "3_Final_Reports", "Phase3_DCF.md")
            with open(p3_path, "w", encoding="utf-8") as f:
                f.write(
                    f"# 테스트사 Phase 3 (v5.1)\n> **분석완료일**: 2026-11-20\n\n"
                    "### 📌 [코드 자동 생성 2] Phase 3 6열 시나리오 밸류에이션 표 (주 지표: PER)\n"
                    "| 시나리오 | 확률 | 핵심 드라이버 가정 | 멀티플 | 적정주가 | 등락률 |\n"
                    "| :--- | :---: | :--- | :--- | :--- | :--- |\n"
                    "| **Bull (호황 상단)** | **25%** | [AI가 전방 호황/가동률 상단 서술] | PER 90% | 100원 | +10% |\n"
                    "| **Base (기본 적정)** | **50%** | 가동률 상단 서술 | PER 65% | 90원 | 0% |\n"
                    "| **Bear (하방 지지)** | **25%** | [AI 작성 필수: Bear 구체 서술] | 하방 | 70원 | -20% |\n"
                    "레드팀 안전핀\n"
                )
            res = vr.validate_company(comp)
            self.assertTrue(any("leftover placeholder" in e for e in res.errors), res.errors)
            self.assertTrue(any("핵심 드라이버 가정" in e for e in res.errors), res.errors)


class Step13BmOpSlopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        cls.bv = bv

    def _make_price_dfs(self, start_p=30000, end_p=40000):
        import pandas as pd
        import numpy as np
        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.linspace(start_p, end_p, 110)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 0.99, "high": prices_w * 1.02,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.full(110, 50000.0)
        })
        dates_d = pd.date_range("2026-06-01", periods=65, freq="B")
        prices_d = np.linspace(end_p * 0.96, end_p, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 0.99, "high": prices_d * 1.01,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 10000.0)
        })
        return df_w, df_d

    def test_high_fixed_cost_low_roe_leverage_model_a_only(self):
        # High fixed cost (35% of sales) + low OPM (10%) + low ROE (7.6% < 12%) + util up + var cost down
        # -> DOL = 4.50x, strong_accel (Base 1.12x / Bull 1.15x) reflected ONLY in Model A; Model B is 100% invariant!
        df_w, df_d = self._make_price_dfs(25000, 32000)
        bench = {"bps": 25000.0, "eps": 2000.0, "pbr": 1.28, "stock_name": "고정비테스트"}
        sec2 = {
            "is_type_b": False, "curr_bps_used": 25000.0, "curr_eps_used": 2000.0,
            "mid_cycle_eps": 2200.0, "mid_cycle_roe": 10.0, "curr_roe": 7.6,
            "qoq_op_pct": 65.0, "op_yoy_used": 95.0,
            "per_3y_p20": 10.0, "per_3y_mean": 14.0, "per_3y_p65": 16.0, "per_3y_p90": 22.0,
            "pbr_3y_p20": 1.0, "pbr_3y_mean": 1.4, "pbr_3y_p65": 1.7, "pbr_3y_p90": 2.4,
        }
        sec8 = {"primary_metric": "PBR", "pbr_min": 0.9, "per_min": 8.0, "pbr_dir": 70.0, "per_dir": 65.0}
        s12 = {"capa_util_pct": 68.0, "curr_opm_pct": 10.0, "total_sc_bn_base_mult": 1.0, "total_sc_bn_bull_mult": 1.0, "scurve_sell_triggered": False}
        tech = {"w_swing_grade": "A", "w_swing_score": 74, "w_mfi14": 58.0, "w_mfi14_12w_max": 64.0}

        r_neutral = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "고정비테스트", bench, df_w, df_d, sec2, 32000,
            sector_type="A", step1_2_res=s12, sec8_res=sec8, tech_snap=tech, ev_implied_g=4.0,
            bm_slope_params={"op_slope": "neutral", "slope_evidence": "high"},
        )
        r_lev = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "고정비테스트", bench, df_w, df_d, sec2, 32000,
            sector_type="A", step1_2_res=s12, sec8_res=sec8, tech_snap=tech, ev_implied_g=4.0,
            bm_slope_params={
                "bm_core_driver": "감가상각 고정비(35%) 기반 가동률(68%→82%) 및 변동비율 하락",
                "fixed_cost_ratio_pct": 35.0,
                "util_trend": "up",
                "var_cost_trend": "down",
                "slope_evidence": "high",
            },
        )
        # Model B MUST be 100% untouched!
        self.assertEqual(r_lev["base_auto"], r_neutral["base_auto"])
        self.assertEqual(r_lev["bull_auto"], r_neutral["bull_auto"])
        self.assertEqual(r_lev["bear_auto"], r_neutral["bear_auto"])
        # Step 1.3 must compute DOL = 4.50x and reflect strong_accel ONLY in Model A
        s13 = r_lev["step1_3_bm_slope"]
        self.assertAlmostEqual(s13["dol"], 4.5, places=2)
        self.assertTrue(s13["is_high_fixed_cost"])
        self.assertEqual(s13["final_grade"], "strong_accel")
        self.assertAlmostEqual(r_lev["op_slope_base_mult"], 1.12, places=4)
        self.assertAlmostEqual(r_lev["op_slope_bull_mult"], 1.15, places=4)
        self.assertGreater(r_lev["base_auto_a"], r_neutral["base_auto_a"])
        self.assertGreater(r_lev["bull_auto_a"], r_neutral["bull_auto_a"])

    def test_anti_peakout_guard1_physical_capa_ceiling(self):
        # Case A: 96.4% full utilization + NO expansion/ASP hike + negative QoQ (-6.0%) -> auto downgrade to decel (0.94/0.92)
        r_rollover = self.bv.compute_step1_3_bm_op_slope(
            "064760", "천장테스트", {},
            sec2_res={"op_yoy_used": 37.7, "qoq_op_pct": -6.0, "curr_roe": 15.1, "is_type_b": False},
            step1_2_res={"capa_util_pct": 96.4, "curr_opm_pct": 28.3},
            sector_type="A", op_slope="accel", slope_evidence="high",
            capa_expand=False, asp_up=False,
        )
        self.assertTrue(r_rollover["ceiling_guard_triggered"])
        self.assertEqual(r_rollover["final_grade"], "decel")
        self.assertAlmostEqual(r_rollover["op_slope_base_mult"], 0.94, places=4)
        self.assertTrue(r_rollover["op_slope_decel_warn"])

        # Case B: 98.9% full utilization + flat/positive QoQ (+0.6%) + NO expansion -> cap upside to neutral (1.00)
        r_cap = self.bv.compute_step1_3_bm_op_slope(
            "234080", "천장캡테스트", {},
            sec2_res={"op_yoy_used": 32.9, "qoq_op_pct": 0.6, "curr_roe": 12.3, "is_type_b": False},
            step1_2_res={"capa_util_pct": 98.9, "curr_opm_pct": 14.1},
            sector_type="A", op_slope="accel", slope_evidence="high",
            capa_expand=False, asp_up=False,
        )
        self.assertTrue(r_cap["ceiling_guard_triggered"])
        self.assertEqual(r_cap["final_grade"], "neutral")
        self.assertAlmostEqual(r_cap["op_slope_base_mult"], 1.00, places=4)

        # Case C: Confirmed Capa expansion exempts physical ceiling guard -> accel preserved
        r_exp = self.bv.compute_step1_3_bm_op_slope(
            "234080", "증설예외테스트", {},
            sec2_res={"op_yoy_used": 32.9, "qoq_op_pct": 5.0, "curr_roe": 12.3, "is_type_b": False},
            step1_2_res={"capa_util_pct": 96.0, "curr_opm_pct": 14.1},
            sector_type="A", op_slope="accel", slope_evidence="high",
            capa_expand=True, asp_up=False,
        )
        self.assertFalse(r_exp["ceiling_guard_triggered"])
        self.assertAlmostEqual(r_exp["op_slope_base_mult"], 1.06, places=4)

    def test_anti_peakout_guard2_priced_in_overheating_asymmetric(self):
        # 1 hot flag (EV g > +15%) halves upside boost: 1.12 -> 1.06
        r_1hot = self.bv.compute_step1_3_bm_op_slope(
            "999999", "선반영1", {},
            sec2_res={"op_yoy_used": 40.0, "qoq_op_pct": 20.0, "curr_roe": 14.0},
            step1_2_res={"capa_util_pct": 78.0, "curr_opm_pct": 15.0},
            op_slope="strong_accel", slope_evidence="high",
            ev_implied_g=22.0, curr_pbr=1.5, pbr_p90=2.5,
            tech_snap={"w_mfi14": 60.0, "w_mfi14_12w_max": 65.0},
        )
        self.assertTrue(r_1hot["priced_in_guard_triggered"])
        self.assertAlmostEqual(r_1hot["op_slope_base_mult"], 1.06, places=4)

        # 2+ hot flags (EV g > +15% AND PBR >= p90*0.95) strips upside to 1.00
        r_2hot = self.bv.compute_step1_3_bm_op_slope(
            "999999", "선반영2", {},
            sec2_res={"op_yoy_used": 40.0, "qoq_op_pct": 20.0, "curr_roe": 14.0},
            step1_2_res={"capa_util_pct": 78.0, "curr_opm_pct": 15.0},
            op_slope="strong_accel", slope_evidence="high",
            ev_implied_g=22.0, curr_pbr=2.45, pbr_p90=2.5,
            tech_snap={"w_mfi14": 60.0, "w_mfi14_12w_max": 65.0},
        )
        self.assertTrue(r_2hot["priced_in_guard_triggered"])
        self.assertAlmostEqual(r_2hot["op_slope_base_mult"], 1.00, places=4)

        # Asymmetric safety: downside contraction penalty is NEVER weakened by overheating flags!
        r_down = self.bv.compute_step1_3_bm_op_slope(
            "999999", "하방보존", {},
            sec2_res={"op_yoy_used": -10.0, "qoq_op_pct": -20.0, "curr_roe": 8.0},
            step1_2_res={"capa_util_pct": 70.0, "curr_opm_pct": 8.0},
            op_slope="contraction", slope_evidence="high",
            ev_implied_g=25.0, curr_pbr=2.5, pbr_p90=2.5,
            tech_snap={"w_mfi14": 82.0, "w_mfi14_12w_max": 85.0},
        )
        self.assertAlmostEqual(r_down["op_slope_base_mult"], 0.88, places=4)
        self.assertAlmostEqual(r_down["op_slope_bull_mult"], 0.85, places=4)

    def test_anti_peakout_guard3_evidence_tier_and_track2_block(self):
        # Medium evidence halves upside (1.12 -> 1.06); Low evidence blocks upside (1.00)
        r_med = self.bv.compute_step1_3_bm_op_slope(
            "999999", "신뢰도중", {}, step1_2_res={"capa_util_pct": 75.0, "curr_opm_pct": 15.0},
            op_slope="strong_accel", slope_evidence="medium",
        )
        self.assertTrue(r_med["evidence_guard_triggered"])
        self.assertAlmostEqual(r_med["op_slope_base_mult"], 1.06, places=4)

        r_low = self.bv.compute_step1_3_bm_op_slope(
            "999999", "신뢰도하", {}, step1_2_res={"capa_util_pct": 75.0, "curr_opm_pct": 15.0},
            op_slope="strong_accel", slope_evidence="low",
        )
        self.assertAlmostEqual(r_low["op_slope_base_mult"], 1.00, places=4)

        # Track 2 MUST be blocked when op_slope_decel_warn is True!
        df_w, df_d = self._make_price_dfs(30000, 42000)
        sec2 = {"is_type_b": False, "op_yoy_used": 25.0, "qoq_op_pct": -5.0}
        sec3_ok = {
            "base_auto": 40000, "base_auto_a": 48000, "bull_auto_a": 56000,
            "tp1_price": 45000, "bear_auto": 30000, "is_low_vol_box": False,
            "is_peak_trap": False, "scurve_sell_triggered": False,
            "op_slope_decel_warn": False, "scurve_info": {"is_phase2": True},
        }
        sec3_decel = dict(sec3_ok, op_slope_decel_warn=True)
        s4_ok = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3_ok, anchor_price=42000)
        s4_decel = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3_decel, anchor_price=42000)
        self.assertTrue(s4_ok["is_track2"])
        self.assertFalse(s4_decel["is_track2"])

        # Validator must catch Track 2 violation if SSOT has both op_slope_decel_warn=True & is_track2=True
        bad_ssot = json.loads(json.dumps(_load(GOLDEN[0])))
        bad_ssot["step1_3_bm_slope"] = {"op_slope_base_mult": 0.94, "op_slope_bull_mult": 0.92, "op_slope_decel_warn": True}
        bad_ssot["section3"]["op_slope_decel_warn"] = True
        bad_ssot["section4"]["is_track2"] = True
        r_val = vr.Result("track2_decel_violation")
        vr.check_ssot(bad_ssot, r_val)
        self.assertTrue(any("is_track2" in e for e in r_val.errors), r_val.errors)

    def test_orchestrator_step13_inheritance_diff_table_and_patch_1d(self):
        import types
        from unittest import mock
        import ksa_orchestrator as ko

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "스텝13테스트")
            db = os.path.join(comp, "2_Translated_DB")
            rpt = os.path.join(comp, "3_Final_Reports")
            wt = os.path.join(comp, "Weekly_Trend")
            os.makedirs(db)
            os.makedirs(rpt)
            os.makedirs(wt)

            prev_ssot = json.loads(json.dumps(_load(GOLDEN[0])))
            prev_ssot["version"] = "5.2"
            prev_ssot["step1_3_bm_slope"] = {
                "bm_core_driver": "감가상각 고정비 기반 가동률 상승",
                "fixed_cost_ratio_pct": 34.0,
                "var_cost_ratio_pct": 54.0,
                "dol": 3.8,
                "is_high_fixed_cost": True,
                "util_trend": "up",
                "var_cost_trend": "down",
                "input_mode": "explicit_op_slope",
                "raw_grade": "strong_accel",
                "final_grade": "strong_accel",
                "slope_evidence": "high",
                "capa_expand": True,
                "asp_up": False,
                "has_explicit_inputs": True,
                "op_slope_base_mult": 1.12,
                "op_slope_bull_mult": 1.15,
                "guardrail_summary": "🟢 3중 안티-피크아웃 가드레일 정상 통과",
            }
            ssot_path = os.path.join(db, "valuation_metrics.json")
            with open(ssot_path, "w", encoding="utf-8") as f:
                json.dump(prev_ssot, f, ensure_ascii=False)

            args = types.SimpleNamespace(
                corp_name="스텝13테스트", code=None, years=10, sector_type=None, rerating_date=None,
                base_target=None, bull_target=None, dart_exposure=None, forward_eps=None, forward_eps_g=None,
                expected_dps=None, non_op_assets=None, net_debt=None, distb_shares=0, total_shares=0,
                fcf=None, norm_fcf=None, s_curve_phase2=False, early_ignition=False, no_s_curve=False,
                penetration_pct=None, second_penetration_pct=None, bottleneck_grade=None, bottleneck_months=None,
                capa_util_pct=None, payout_ratio=None, tsr_pct=None, buyback_cliff=False,
                mezzanine_eok=None, mezzanine_pct=None, related_party_eok=None, listed_parent_sales=False,
                governance_discount=None, gov_note=None, anchor_price=None,
                shortage_easing=False, slope_decel=False, policy_headwind=False, clear_sell_signals=False,
                bm_core_driver=None, fixed_cost_ratio=None, var_cost_ratio=None, util_trend=None,
                var_cost_trend=None, op_slope=None, slope_evidence=None, capa_expand=False, asp_up=False,
                clear_bm_slope=False, wacc=0.09, terminal=0.02, skip_pdf=True, pdf_dirs=None,
                include_raw_pdfs=False, primary_keywords=None, keywords=None, max_pages=18,
            )
            captured = {}
            def _fake_bt(*a, **kw):
                captured.update(kw)

            with mock.patch.object(ko, "ensure_company_structure", return_value=comp), \
                 mock.patch.object(ko, "ensure_fresh_mystock_excel", return_value={"refreshed": False, "reason": "mocked"}), \
                 mock.patch.object(ko, "run_valuation_backtest", side_effect=_fake_bt), \
                 mock.patch.object(ko, "append_extended_ssot_tables"), \
                 mock.patch.object(ko, "refresh_price_eq_in_ssot"), \
                 mock.patch.object(ko, "build_ai_prep_digest", return_value=""):
                ko.cmd_prep(args)

            self.assertEqual(captured["bm_core_driver"], "감가상각 고정비 기반 가동률 상승")
            self.assertAlmostEqual(captured["fixed_cost_ratio"], 34.0)
            self.assertAlmostEqual(captured["var_cost_ratio"], 54.0)
            self.assertEqual(captured["util_trend"], "up")
            self.assertEqual(captured["var_cost_trend"], "down")
            self.assertEqual(captured["op_slope"], "strong_accel")
            self.assertTrue(captured["capa_expand"])

            diff_md = ko.format_ssot_comparison_table({}, prev_ssot, "스텝13테스트")
            self.assertIn("직전 vs 신규 SSOT 비교표", diff_md)
            self.assertIn("Step 1.3", diff_md)
            self.assertIn("DOL 3.80x", diff_md)
            self.assertIn("대안 B 적정가", diff_md)
            self.assertIn("대안 A 적정가", diff_md)

            # Verify patch_ssot updates [코드 자동 생성 1-D] and validator checks Step 1.3 on v5.2
            with open(os.path.join(db, "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write(
                    "### 📌 [코드 자동 생성 1-D] Step 1.3 테스트\n"
                    "| 항목 | 값 |\n| :--- | :--- |\n| 계수 | ×1.1200 |\n"
                )
            p1_path = os.path.join(rpt, "Phase1_Report.md")
            with open(p1_path, "w", encoding="utf-8") as f:
                f.write(
                    f"# 스텝13테스트 Phase 1 (v5.2)\n> **분석완료일**: 2026-11-20 | **단일 기준 주가**: {prev_ssot['anchor_price']:,}원\n\n"
                    "## 1. BM\n## 2. Step 1.2\n## 3. Step 1.5\n"
                    "## 4. 원가 구조 및 Step 1.3\n"
                    "### 📌 [코드 자동 생성 1-D] Step 1.3 구버전\n"
                    "| 항목 | 값 |\n| :--- | :--- |\n| 계수 | ×1.0000 |\n\n"
                    "## 5. Step 1.8\n## 6. Step 3.5\n## 7. 공식\n## 8. Step 2.0\n"
                )
            with open(os.path.join(wt, "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write("| 가설 | 내용 | QoQ | 근거 | Kill-Switch | 판정 |\n| --- | --- | --- | --- | --- | --- |\n")
            ko.patch_ssot_into_reports(comp)
            p1_after = open(p1_path, encoding="utf-8").read()
            self.assertIn("×1.1200", p1_after)
            self.assertNotIn("×1.0000", p1_after)
            res_ok = vr.validate_company(comp)
            self.assertEqual(res_ok.errors, [], res_ok.errors)

            # Removing Step 1.3 from a v5.2 Phase 1 must FAIL validator
            with open(p1_path, "w", encoding="utf-8") as f:
                f.write(p1_after.replace("Step 1.3", "원가분석"))
            res_fail = vr.validate_company(comp)
            self.assertTrue(any("Step 1.3" in e for e in res_fail.errors), res_fail.errors)

    def test_parse_pdf_captures_dart_cost_by_nature_without_company_name(self):
        from unittest import mock
        import parse_pdf as pp

        class _FakePage:
            def __init__(self, txt):
                self._txt = txt
            def extract_text(self):
                return self._txt

        class _FakeReader:
            def __init__(self, _path):
                self.pages = [
                    _FakePage("표지 - 테스트반도체 2026년 3분기보고서"),
                    _FakePage("일반 개요 페이지 테스트반도체 소개"),
                    _FakePage("주석 24. 비용의 성격별 분류\n원재료 및 소모품의 사용 450억\n감가상각비 320억\n종업원급여 180억"),
                    _FakePage("생산설비 가동률 현황\n생산능력 1,000 / 생산실적 680 / 평균가동률 68.0%"),
                ]

        with tempfile.TemporaryDirectory() as td:
            pdf_p = os.path.join(td, "[테스트반도체]분기보고서(2026.11.14).pdf")
            with open(pdf_p, "wb") as f:
                f.write(b"%PDF-1.4\n")
            out_md = os.path.join(td, "verbatim.md")
            with mock.patch.object(pp.pypdf, "PdfReader", _FakeReader):
                pp.batch_verbatim_extract(
                    [td],
                    ["테스트반도체", "반도체", "소부장"],
                    output_md=out_md,
                    primary_keywords=["테스트반도체"],
                    max_pages_total=4,
                )
            content = open(out_md, encoding="utf-8").read()
            self.assertIn("비용의 성격별 분류", content)
            self.assertIn("평균가동률 68.0%", content)
            self.assertIn("Step1.3 비용·가동률", content)


class PatchV521CyclicalCapexAndIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        cls.bv = bv

    def _make_sample_dfs(self, n_weeks=270, start_p=35000, end_p=66800):
        import pandas as pd
        import numpy as np

        dates_w = pd.date_range("2021-09-03", periods=n_weeks, freq="W-FRI")
        # Construct realistic 5Y PBR cycle: 2021-2023 normal upcycle, 2024-2025 trough, 2026-05 spike (177,800), then 66,800
        prices = np.linspace(start_p, end_p, n_weeks)
        prices[:100] = np.linspace(60000, 75000, 100)       # 5Y normal upcycle (~2.8-3.8x)
        prices[100:210] = np.linspace(45000, 28000, 110)    # 2024-2025 trough (~1.2-2.0x)
        prices[210:255] = np.linspace(50000, 177800, 45)    # 2026 short-term spike (up to 7.73x)
        prices[255:] = np.linspace(110000, end_p, n_weeks - 255)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices * 0.99, "high": prices * 1.03,
            "low": prices * 0.97, "close": prices, "vol": np.full(n_weeks, 500000.0),
        })
        dates_d = pd.date_range("2026-08-20", periods=65, freq="B")
        prices_d = np.linspace(80000, end_p, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 1.01, "high": prices_d * 1.02,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 250000.0),
        })
        s5 = pd.DataFrame({
            "date": dates_w.strftime("%Y-%m-%d"),
            "price": prices,
            "BPS": np.full(n_weeks, 23439.0),
            "PBR": prices / 23439.0,
            "PER": np.where(prices > 0, prices / 1500.0, np.nan),
        })
        return df_w, df_d, s5

    def _make_dart_ts_tax_distorted(self, s5):
        import pandas as pd

        # 20 quarters (5 full years) of TTM data: 2022-2024 upcycle (ROE 14~18%, mid-cycle ROE ~14.5%),
        # 2025-2026 trough (OP=314eok, Core NOPAT ROE 5.17%), BUT latest 3Q26 has +212eok one-off tax credit
        # so headline NI=534eok (headline ROE=11.28%)!
        sh = 19245628.0
        eq = 4731.9e8
        rows_s3 = []
        for i in range(20):
            yr = 2022 + (i // 4)
            q = f"{(i % 4) + 1}Q"
            if i < 12:
                op = 600e8
                ni = 520e8
                roe = 15.5
            elif i < 19:
                op = 356e8
                ni = 342e8
                roe = 7.6
            else:
                op = 313.8e8
                ni = 533.7e8  # inflated by +211.8eok one-off deferred tax credit
                roe = 11.28
            rows_s3.append({
                "Year": yr, "Quarter": q, "매출액": 3200e8, "영업이익": op,
                "당기순이익": ni, "지배순이익": ni, "자본총계": eq, "지배자본": eq,
                "현재주식수": sh, "BPS": eq / sh, "EPS": ni / sh, "ROE": roe,
            })
        s3 = pd.DataFrame(rows_s3)
        s2 = pd.DataFrame([
            {"Year": 2025, "Quarter": "3Q", "매출액": 832e8, "영업이익": 52.9e8, "당기순이익": 28.8e8, "지배순이익": 28.8e8, "현재주식수": sh, "EPS": 28.8e8 / sh},
            {"Year": 2025, "Quarter": "4Q", "매출액": 855e8, "영업이익": 150.3e8, "당기순이익": 158.6e8, "지배순이익": 158.6e8, "현재주식수": sh, "EPS": 158.6e8 / sh},
            {"Year": 2026, "Quarter": "1Q", "매출액": 768e8, "영업이익": 54.8e8, "당기순이익": 84.5e8, "지배순이익": 84.5e8, "현재주식수": sh, "EPS": 84.5e8 / sh},
            {"Year": 2026, "Quarter": "2Q", "매출액": 809e8, "영업이익": 98.5e8, "당기순이익": 70.4e8, "지배순이익": 70.4e8, "현재주식수": sh, "EPS": 70.4e8 / sh},
            {"Year": 2026, "Quarter": "3Q", "매출액": 734e8, "영업이익": 10.2e8, "당기순이익": 220.2e8, "지배순이익": 220.2e8, "현재주식수": sh, "EPS": 220.2e8 / sh},
        ])
        return {"source": "mock_tax_distorted", "sheet2": s2, "sheet3": s3, "sheet5": s5}

    def test_patch2_and_3_dual_split_and_user_value_trap_switches(self):
        df_w, df_d, s5 = self._make_sample_dfs()
        dart_ts = self._make_dart_ts_tax_distorted(s5)
        bench = {"bps": 24587.0, "eps": 2773.0, "pbr": 2.72, "stock_name": "두산테스나테스트"}
        sec8 = {"primary_metric": "PBR", "pbr_min": 1.01, "per_min": 8.2, "pbr_dir": 58.0, "per_dir": 58.0}
        s12 = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "131970", "두산테스나", dart_ts, scurve_override=True,
            penetration_pct=18.0, second_penetration_pct=11.0,
            bottleneck_grade="B", bottleneck_months=15, capa_util_pct=57.9,
        )
        bm_kw = {
            "fixed_cost_ratio_pct": 70.0, "var_cost_ratio_pct": 22.9,
            "util_trend": "up", "var_cost_trend": "flat", "op_slope": "accel",
            "slope_evidence": "medium", "capa_expand": True, "asp_up": True,
        }

        # MODE 1 (Default: value_trap_override=None) -> Tax distortion caught & A/B FULLY SPLIT!
        # Model B stays conservative Value Trap; Model A shows 5Y Cycle Normalized + Step 1.3/1.2!
        s2_dual = self.bv.compute_section2_value_trap(
            "131970", bench, df_w, dart_ts, 66800,
            sector_type="A", fixed_cost_ratio=70.0, capa_expand=True, util_trend="up", capa_util_pct=57.9,
            value_trap_override=None,
        )
        self.assertTrue(s2_dual["roe_non_op_distortion"])
        self.assertLess(s2_dual["core_nopat_roe"], 8.5)
        self.assertTrue(s2_dual["is_type_b_raw"])
        self.assertTrue(s2_dual["is_dual_split"])
        self.assertEqual(s2_dual["value_trap_mode"], "dual_split_review")
        self.assertTrue(s2_dual["is_type_a2_candidate"])
        self.assertLess(s2_dual["pbr_5y_p90"], s2_dual["pbr_3y_p90"])  # 5Y window filters 2026 short-term bubble spike

        s3_dual = self.bv.compute_section3_stock_nature_and_tp1(
            "131970", "두산테스나", bench, df_w, df_d, s2_dual, 66800,
            sector_type="A", scurve_override=True, step1_2_res=s12, sec8_res=sec8,
            distb_shares=19245628, ev_implied_g=19.0, dart_ts=dart_ts, bm_slope_params=bm_kw,
        )
        self.assertEqual(s3_dual["valuation_regime_mode"], "dual_split_review")
        self.assertIn("가치함정", s3_dual["bull_mult_label"])
        self.assertIn("비함정 정상화", s3_dual["bull_mult_label"])
        # Model A is cleanly separated above Model B (Value Trap anchor)
        self.assertGreater(s3_dual["base_auto_a"], s3_dual["base_auto"] * 1.3)
        self.assertGreater(s3_dual["bull_auto_a"], s3_dual["bull_auto"] * 1.3)
        # Step 1.3 DART divergence guard (-89.6% QoQ) & sheet3 OPM 2nd derivative both active on Model A!
        self.assertTrue(s3_dual["step1_3_bm_slope"]["dart_divergence_warn"])
        self.assertIsNotNone(s3_dual["step1_3_bm_slope"]["opm_accel_pctp"])
        self.assertAlmostEqual(s3_dual["sc_base_mult"], round(1.0 + (s12["total_sc_bn_base_mult"] - 1.0) * 0.5, 4), places=4)
        # SOP stays defensively guarded pending user decision
        s4_dual = self.bv.compute_section4_master_sop_indicators(df_d, df_w, s2_dual, s3_dual, anchor_price=66800)
        self.assertTrue(s4_dual["is_value_trap_hold"])
        self.assertIn("--no-value-trap", s4_dual["sop_mode_desc"])

        # MODE 2 (User confirms --value-trap -> value_trap_override=True): BOTH B & A locked to Type B!
        s2_vt = self.bv.compute_section2_value_trap(
            "999999", bench, df_w, dart_ts, 66800,
            sector_type="D", fixed_cost_ratio=15.0, capa_expand=False, util_trend="flat", capa_util_pct=60.0,
            value_trap_override=True,
        )
        self.assertEqual(s2_vt["value_trap_mode"], "confirmed_type_b")
        self.assertFalse(s2_vt["is_dual_split"])
        self.assertTrue(s2_vt["is_type_b"])
        s3_vt = self.bv.compute_section3_stock_nature_and_tp1(
            "999999", "가치함정확정", bench, df_w, df_d, s2_vt, 66800,
            sector_type="D", scurve_override=True, step1_2_res=s12, sec8_res=sec8,
            distb_shares=19245628, dart_ts=dart_ts, bm_slope_params=bm_kw,
        )
        self.assertEqual(s3_vt["valuation_regime_mode"], "type_b_value_trap")
        self.assertIn("유형 B 확정", s3_vt["bull_mult_label"])
        self.assertNotIn("상위 90%", s3_vt["bull_mult_label"])
        self.assertEqual(s3_vt["base_auto_a"], s3_vt["base_auto"])
        self.assertEqual(s3_vt["bull_auto_a"], s3_vt["bull_auto"])

        # MODE 3 (User confirms --no-value-trap -> value_trap_override=False): BOTH B & A + SOP unlock to 5Y Cycle!
        s2_nt = self.bv.compute_section2_value_trap(
            "131970", bench, df_w, dart_ts, 66800,
            sector_type="A", fixed_cost_ratio=70.0, capa_expand=True, util_trend="up", capa_util_pct=57.9,
            value_trap_override=False,
        )
        self.assertEqual(s2_nt["value_trap_mode"], "confirmed_non_trap")
        self.assertFalse(s2_nt["is_dual_split"])
        self.assertFalse(s2_nt["is_type_b"])
        self.assertTrue(s2_nt["is_type_a2_capex_trough"])
        s3_nt = self.bv.compute_section3_stock_nature_and_tp1(
            "131970", "두산테스나", bench, df_w, df_d, s2_nt, 66800,
            sector_type="A", scurve_override=True, step1_2_res=s12, sec8_res=sec8,
            distb_shares=19245628, ev_implied_g=19.0, dart_ts=dart_ts, bm_slope_params=bm_kw,
        )
        self.assertEqual(s3_nt["valuation_regime_mode"], "type_a2_capex_trough")
        self.assertIn("유형 A-2 비함정 확정", s3_nt["bull_mult_label"])
        self.assertGreater(s3_nt["base_auto"], s3_vt["base_auto"])
        self.assertGreater(s3_nt["bull_auto"], s3_vt["bull_auto"])
        # Model A matches Dual-Split Model A cleanly!
        self.assertEqual(s3_nt["base_auto_a"], s3_dual["base_auto_a"])
        self.assertEqual(s3_nt["bull_auto_a"], s3_dual["bull_auto_a"])
        # SOP unlocked to realistic pullback/Track 1 ladder, while Track 2 stays blocked during -89.6% QoQ trough
        s4_nt = self.bv.compute_section4_master_sop_indicators(df_d, df_w, s2_nt, s3_nt, anchor_price=66800)
        self.assertFalse(s4_nt["is_value_trap_hold"])
        self.assertFalse(s4_nt["is_track2"])
        self.assertGreater(s4_nt["buy1"], s4_dual["buy1"])
        self.assertGreater(s4_nt["avg_buy_price"], s4_dual["avg_buy_price"])
        self.assertGreater(s4_nt["buy3"], s4_dual["buy3"])
        self.assertLess(s4_nt["init_stop_pin"], s4_nt["buy1"])

    def test_orchestrator_inherits_and_clears_value_trap_override(self):
        import types
        from unittest import mock
        import ksa_orchestrator as ko

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "함정스위치테스트")
            db = os.path.join(comp, "2_Translated_DB")
            os.makedirs(db)
            ssot_path = os.path.join(db, "valuation_metrics.json")
            with open(ssot_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "stock_code": "131970",
                        "anchor_price": 66800,
                        "input_params": {"value_trap_override": False},
                        "section2": {"value_trap_override": False, "value_trap_mode": "confirmed_non_trap"},
                    },
                    f,
                    ensure_ascii=False,
                )

            def _base_args(**over):
                d = dict(
                    corp_name="함정스위치테스트", code=None, years=10, sector_type=None, rerating_date=None,
                    base_target=None, bull_target=None, dart_exposure=None, forward_eps=None, forward_eps_g=None,
                    expected_dps=None, non_op_assets=None, net_debt=None, distb_shares=0, total_shares=0,
                    fcf=None, norm_fcf=None, s_curve_phase2=False, early_ignition=False, no_s_curve=False,
                    penetration_pct=None, second_penetration_pct=None, bottleneck_grade=None, bottleneck_months=None,
                    capa_util_pct=None, payout_ratio=None, tsr_pct=None, buyback_cliff=False,
                    mezzanine_eok=None, mezzanine_pct=None, related_party_eok=None, listed_parent_sales=False,
                    governance_discount=None, gov_note=None, anchor_price=None,
                    shortage_easing=False, slope_decel=False, policy_headwind=False, clear_sell_signals=False,
                    bm_core_driver=None, fixed_cost_ratio=None, var_cost_ratio=None, util_trend=None,
                    var_cost_trend=None, op_slope=None, slope_evidence=None, capa_expand=False, asp_up=False,
                    clear_bm_slope=False, value_trap=False, no_value_trap=False, clear_value_trap=False,
                    wacc=0.09, terminal=0.02, skip_pdf=True, pdf_dirs=None, include_raw_pdfs=False,
                    primary_keywords=None, keywords=None, max_pages=18,
                )
                d.update(over)
                return types.SimpleNamespace(**d)

            captured = {}
            def _fake_bt(*a, **kw):
                captured.clear()
                captured.update(kw)

            with mock.patch.object(ko, "ensure_company_structure", return_value=comp), \
                 mock.patch.object(ko, "ensure_fresh_mystock_excel", return_value={"refreshed": False, "reason": "mocked"}), \
                 mock.patch.object(ko, "run_valuation_backtest", side_effect=_fake_bt), \
                 mock.patch.object(ko, "append_extended_ssot_tables"), \
                 mock.patch.object(ko, "refresh_price_eq_in_ssot"), \
                 mock.patch.object(ko, "build_ai_prep_digest", return_value=""):
                # 1) Inherit saved value_trap_override=False when omitted
                ko.cmd_prep(_base_args())
                self.assertIs(captured["value_trap_override"], False)
                # 2) Explicit --value-trap overrides to True
                ko.cmd_prep(_base_args(value_trap=True))
                self.assertIs(captured["value_trap_override"], True)
                # 3) --clear-value-trap resets to None (Dual-Split review mode)
                ko.cmd_prep(_base_args(clear_value_trap=True))
                self.assertIsNone(captured["value_trap_override"])

    def test_patch4_red_team_implied_op_never_inverts_under_trough_per(self):
        df_w, df_d, s5 = self._make_sample_dfs()
        bench = {"bps": 23439.0, "eps": 1771.0, "pbr": 2.85, "stock_name": "레드팀테스트"}
        sec2 = {
            "is_type_b": False, "is_type_a2_capex_trough": True,
            "curr_bps_used": 23439.0, "curr_eps_used": 1771.0,
            "mid_cycle_eps": 2831.0, "mid_cycle_roe": 12.9, "curr_roe": 7.6,
            "qoq_op_pct": 10.0, "op_yoy_used": 25.0,
            "per_3y_p20": 14.0, "per_3y_mean": 40.7, "per_3y_p65": 20.5, "per_3y_p90": 90.4,
            "pbr_3y_p20": 1.30, "pbr_3y_mean": 2.50, "pbr_3y_p65": 2.53, "pbr_3y_p90": 4.66,
            "pbr_5y_p20": 1.59, "pbr_5y_median": 2.30, "pbr_5y_p65": 2.77, "pbr_5y_p90": 3.84,
        }
        sec8 = {"primary_metric": "PBR", "pbr_min": 1.01, "per_min": 8.2, "pbr_dir": 58.0, "per_dir": 58.0}
        s3 = self.bv.compute_section3_stock_nature_and_tp1(
            "131970", "레드팀테스트", bench, df_w, df_d, sec2, 66800,
            sector_type="A", sec8_res=sec8, distb_shares=19245628,
        )
        # Bull annual implied OP must strictly exceed Base annual implied OP and reflect normalized PER (~20.5x, not 40.7x/90.4x)
        self.assertGreater(s3["implied_op_base_a_eok"], 400.0)
        self.assertGreater(s3["implied_op_bull_a_eok"], s3["implied_op_base_a_eok"])

    def test_v522_orchestrator_banner_digest_and_validator_value_trap_modes(self):
        import copy
        import ksa_orchestrator as ko
        import validate_report as vr

        base_ssot = {
            "version": "5.2",
            "stock_code": "131970",
            "anchor_price": 66800,
            "bench": {"close": 66800, "bps": 23439, "eps": 1771},
            "sotp": {"sotp_triggered": False, "non_op_max_ratio_pct": 8.1, "non_op_assets_eok": 365.2},
            "step1_2_bottleneck": {"bottleneck_grade": "B", "bottleneck_lead_time_months": 15, "capa_util_pct": 57.9, "is_phase2": True},
            "step1_3_bm_slope": {"bm_core_driver": "고정비 테스트", "guardrail_summary": "정상", "op_slope_base_mult": 1.0, "op_slope_bull_mult": 1.0},
            "step1_8_k_return": {"kgov_mult": 1.0, "payout_ratio_pct": 8.4, "tsr_pct": 8.4},
            "reverse_dcf": {"status": "success", "price": 66800, "distb_shares": 19245628, "total_shares": 19327238, "net_debt_eok": 2320.1, "fcf_eok": -643.2, "norm_fcf_eok": 520.0},
            "section2": {
                "value_trap_mode": "dual_split_review",
                "is_type_b": True,
                "is_dual_split": True,
                "value_trap_override": None,
                "roe_non_op_distortion": True,
                "curr_roe": 11.28,
                "core_nopat_roe": 5.17,
                "qoq_summary_str": "매출 +5%",
                "kill_switch_guide": "영업이익 < 80억",
            },
            "section3": {
                "bear_auto": 16410, "base_auto": 30490, "bull_auto": 58650,
                "base_auto_a": 59800, "bull_auto_a": 92000,
                "tp1_price": 58650, "tp1_price_a": 72000,
                "base_mult_a": 1.04, "bull_mult_a": 1.06,
            },
            "section4": {
                "d_close": 66800, "buy1": 16410, "buy2": 21620, "buy3": 26830,
                "avg_buy_price": 21620, "init_stop_pin": 15590, "poc_low": 67620, "poc_high": 77440,
                "is_value_trap_hold": True, "is_track2": False,
            },
            "canonical_html_tag": (
                '<div id="dcf-calculator-root" data-price="66800" data-shares="19245628" data-total-shares="19327238" '
                'data-net-debt="2320.1" data-bear="16410" data-base="30490" data-bull="58650" '
                'data-base-a="59800" data-bull-a="92000" data-tp1="58650" data-tp1-a="72000" '
                'data-buy1="16410" data-buy2="21620" data-buy3="26830" data-stop-pin="15590" data-poc-low="67620"></div>'
            ),
            "data_quality": {"status": "ok", "warnings": []},
        }

        # 1) Comparison table includes Dual-Split guidance banner
        cmp_dual = ko.format_ssot_comparison_table({}, base_ssot, "분리테스트")
        self.assertIn("가치함정 판정 안내", cmp_dual)
        self.assertIn("--no-value-trap", cmp_dual)

        # 2) Validator passes clean dual_split_review and catches broken confirmed_non_trap mismatch
        res_ok = vr.Result("dual_ok")
        vr.check_ssot(base_ssot, res_ok)
        self.assertEqual(res_ok.errors, [])

        bad_nt = copy.deepcopy(base_ssot)
        bad_nt["section2"]["value_trap_mode"] = "confirmed_non_trap"
        bad_nt["section2"]["is_type_b"] = False
        bad_nt["section2"]["is_dual_split"] = False
        # Intentionally leave is_value_trap_hold=True to verify validator catches inconsistency
        res_bad = vr.Result("nt_mismatch")
        vr.check_ssot(bad_nt, res_bad)
        self.assertTrue(any("confirmed_non_trap" in e for e in res_bad.errors))

        # 3) append_extended_ssot_tables + build_ai_prep_digest reflect dual_split & confirmed_non_trap cleanly
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "2_Translated_DB")
            os.makedirs(db)
            ssot_p = os.path.join(db, "valuation_metrics.json")
            auto_p = os.path.join(db, "auto_tables.md")
            with open(ssot_p, "w", encoding="utf-8") as f:
                json.dump(base_ssot, f, ensure_ascii=False)
            with open(auto_p, "w", encoding="utf-8") as f:
                f.write("### 📌 [코드 자동 생성 1]\n| a | b |\n")
            ko.append_extended_ssot_tables(ssot_p)
            auto_txt = open(auto_p, encoding="utf-8").read()
            self.assertIn("A/B 분리 판독 — 확정 전 보류", auto_txt)
            digest_p = ko.build_ai_prep_digest(td, "분리테스트")
            digest_txt = open(digest_p, encoding="utf-8").read()
            self.assertIn("일회성 ROE 착시 보정 활성", digest_txt)
            self.assertIn("가치함정 A/B 분리 판독 모드", digest_txt)

    def test_v523_kr_dol_continuous_scale_and_consensus_absorption(self):
        import pandas as pd
        import validate_report as vr

        s3 = pd.DataFrame({
            "매출액": [1000, 1020, 1040, 1060, 1100, 1150, 1200, 1250, 1300, 1350],
            "영업이익": [100, 103, 106, 110, 118, 128, 138, 148, 158, 168],
        })
        dart_ts = {"sheet3": s3}
        s2_ok = {"op_yoy_used": 15.0, "qoq_op_pct": 5.0, "curr_roe": 13.0, "is_type_b": False}

        def _run_s13(**kw):
            s12 = {"capa_util_pct": kw.pop("util", 80.0), "curr_opm_pct": kw.pop("opm", 12.0)}
            return self.bv.compute_step1_3_bm_op_slope(
                "000000", "KR테스트", dart_ts, sec2_res=s2_ok, step1_2_res=s12, sector_type="A", **kw
            )

        # 1) KR-DOL continuous scaling (dol_ref=2.5, range 0.6~1.4, quant_driver_synthesis only)
        r_d10 = _run_s13(fixed_cost_ratio_pct=0.0, var_cost_ratio_pct=88.0, util_trend="up")
        r_d25 = _run_s13(fixed_cost_ratio_pct=18.0, var_cost_ratio_pct=70.0, util_trend="up")
        r_d60 = _run_s13(fixed_cost_ratio_pct=60.0, var_cost_ratio_pct=28.0, util_trend="up")
        r_d60_dn = _run_s13(fixed_cost_ratio_pct=60.0, var_cost_ratio_pct=28.0, util_trend="down")
        r_bke_up = _run_s13(fixed_cost_ratio_pct=40.0, var_cost_ratio_pct=57.0, util_trend="up", opm=3.0)
        r_bke_dn = _run_s13(fixed_cost_ratio_pct=40.0, var_cost_ratio_pct=57.0, util_trend="down", opm=3.0)
        r_exp = _run_s13(fixed_cost_ratio_pct=60.0, var_cost_ratio_pct=28.0, op_slope="accel")
        self.assertAlmostEqual(r_d10["dol_scale"], 0.60, places=3)
        self.assertAlmostEqual(r_d10["op_slope_base_mult"], 1.0360, places=4)
        self.assertAlmostEqual(r_d25["dol_scale"], 1.00, places=3)
        self.assertAlmostEqual(r_d25["op_slope_base_mult"], 1.0600, places=4)
        self.assertAlmostEqual(r_d60["dol_scale"], 1.40, places=3)
        self.assertAlmostEqual(r_d60["op_slope_base_mult"], 1.0840, places=4)
        self.assertAlmostEqual(r_d60_dn["op_slope_base_mult"], 0.9160, places=4)
        # Asymmetric breakeven guard (OPM < 5%): upside unamplified, downside amplified
        self.assertAlmostEqual(r_bke_up["dol_scale"], 1.00, places=3)
        self.assertAlmostEqual(r_bke_dn["dol_scale"], 1.40, places=3)
        self.assertAlmostEqual(r_exp["dol_scale"], 1.00, places=3)

        # 2) KR-Consensus upside-only absorption (5% / 15%) & Model B invariance
        df_w, df_d, _ = self._make_sample_dfs()
        bench = {"stock_name": "KR테스트", "eps": 1000.0, "bps": 10000.0, "per": 12.0, "pbr": 1.2}
        sec2 = {
            "is_type_b": False, "is_dual_split": False, "is_type_a2_capex_trough": False,
            "curr_roe": 12.0, "op_yoy_used": 18.0, "qoq_op_pct": 5.0,
            "per_3y_p20": 8.0, "per_3y_p65": 12.0, "per_3y_p90": 16.0, "per_3y_mean": 11.5,
            "pbr_3y_p20": 0.9, "pbr_3y_p65": 1.3, "pbr_3y_p90": 1.8, "pbr_3y_mean": 1.25,
            "pbr_5y_p20": 0.9, "pbr_5y_median": 1.2, "pbr_5y_p65": 1.3, "pbr_5y_p90": 1.8,
            "per_10y_min": 7.5, "pbr_10y_min": 0.85,
        }
        tech_a = {"w_swing_grade": "A", "w_swing_score": 80, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0}
        tech_c = {"w_swing_grade": "C", "w_swing_score": 35, "w_mfi14": 35.0, "w_mfi14_12w_max": 50.0}
        s12_n = {"capa_util_pct": 75.0, "curr_opm_pct": 12.0, "total_sc_bn_base_mult": 1.0, "total_sc_bn_bull_mult": 1.0, "scurve_sell_triggered": False}
        bm_up = {"fixed_cost_ratio_pct": 60.0, "var_cost_ratio_pct": 28.0, "util_trend": "up"}
        bm_dn = {"fixed_cost_ratio_pct": 60.0, "var_cost_ratio_pct": 28.0, "util_trend": "down"}

        # Fwd EPS +20% (>=15% -> 100% absorb) with 50:50 PER/PBR blend -> 1.0840 -> 1.0420
        s3_a = self.bv.compute_section3_stock_nature_and_tp1(
            "000000", "KR테스트", bench, df_w, df_d, sec2, 12000.0,
            forward_eps=1200.0, step1_2_res=s12_n,
            sec8_res={"primary_metric": "PER", "per_dir": 60.0, "pbr_dir": 60.0},
            tech_snap=tech_a, dart_ts=dart_ts, bm_slope_params=bm_up,
        )
        self.assertAlmostEqual(s3_a["step1_3_bm_slope"]["op_slope_base_mult_pre_absorb"], 1.0840, places=4)
        self.assertAlmostEqual(s3_a["step1_3_bm_slope"]["op_slope_base_mult"], 1.0420, places=4)
        self.assertEqual(s3_a["step1_3_bm_slope"]["consensus_absorb_ratio"], 1.0)

        # Downside decel never absorbed, and Model B strictly invariant
        s3_dn = self.bv.compute_section3_stock_nature_and_tp1(
            "000000", "KR테스트", bench, df_w, df_d, sec2, 12000.0,
            forward_eps=1300.0, step1_2_res=s12_n,
            sec8_res={"primary_metric": "PER", "per_dir": 60.0, "pbr_dir": 40.0},
            tech_snap=tech_a, dart_ts=dart_ts, bm_slope_params=bm_dn,
        )
        self.assertAlmostEqual(s3_dn["step1_3_bm_slope"]["op_slope_base_mult"], 0.9160, places=4)
        self.assertEqual(s3_dn["step1_3_bm_slope"]["consensus_absorb_ratio"], 0.0)

        s3_up_same = self.bv.compute_section3_stock_nature_and_tp1(
            "000000", "KR테스트", bench, df_w, df_d, sec2, 12000.0,
            forward_eps=1300.0, step1_2_res=s12_n,
            sec8_res={"primary_metric": "PER", "per_dir": 60.0, "pbr_dir": 40.0},
            tech_snap=tech_a, dart_ts=dart_ts, bm_slope_params=bm_up,
        )
        self.assertEqual(s3_dn["base_auto"], s3_up_same["base_auto"])
        self.assertEqual(s3_dn["bull_auto"], s3_up_same["bull_auto"])

        # Weekly Grade-C suspends Fwd EPS -> zero absorption
        s3_c = self.bv.compute_section3_stock_nature_and_tp1(
            "000000", "KR테스트", bench, df_w, df_d, sec2, 12000.0,
            forward_eps=1300.0, step1_2_res=s12_n,
            sec8_res={"primary_metric": "PER", "per_dir": 60.0, "pbr_dir": 40.0},
            tech_snap=tech_c, dart_ts=dart_ts, bm_slope_params=bm_up,
        )
        self.assertTrue(s3_c["forward_eps_suspended"])
        self.assertAlmostEqual(s3_c["step1_3_bm_slope"]["op_slope_base_mult"], 1.0840, places=4)

        # Validator rejects out-of-bounds dol_scale
        res_bad = vr.Result("dol_oob")
        vr.check_ssot({
            "stock_code": "000000",
            "anchor_price": 12000,
            "bench": {"close": 12000},
            "sotp": {"sotp_triggered": False, "non_op_max_ratio_pct": 5.0},
            "step1_2_bottleneck": {"bottleneck_grade": "B", "bottleneck_lead_time_months": 15, "is_phase2": False},
            "step1_3_bm_slope": {"op_slope_base_mult": 1.0, "op_slope_bull_mult": 1.0, "dol_scale": 1.8},
            "step1_8_k_return": {"kgov_mult": 1.0},
            "section2": {"value_trap_mode": "normal_type_a"},
            "section3": {"bear_auto": 9000, "base_auto": 12000, "bull_auto": 15000, "base_auto_a": 12000, "bull_auto_a": 15000, "tp1_price": 12000, "tp1_price_a": 12000},
            "section4": {"d_close": 12000, "buy1": 10000, "buy2": 10500, "buy3": 11000, "avg_buy_price": 10500, "init_stop_pin": 9000, "poc_low": 10800},
            "canonical_html_tag": (
                '<div id="dcf-calculator-root" data-price="12000" data-bear="9000" data-base="12000" data-bull="15000" '
                'data-base-a="12000" data-bull-a="15000" data-tp1="12000" data-tp1-a="12000" '
                'data-buy1="10000" data-buy2="10500" data-buy3="11000" data-stop-pin="9000" data-poc-low="10800"></div>'
            ),
        }, res_bad)
        self.assertTrue(any("dol_scale" in e for e in res_bad.errors), res_bad.errors)


class PatchV53IntegrityAndHierarchyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        cls.bv = bv

    def _make_cyc_dfs(self, n_weeks=265, start_p=20000, end_p=42000):
        import pandas as pd
        import numpy as np
        dates_w = pd.date_range("2021-10-01", periods=n_weeks, freq="W-FRI")
        prices = np.linspace(start_p, end_p, n_weeks)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices * 0.99, "high": prices * 1.02,
            "low": prices * 0.98, "close": prices, "vol": np.full(n_weeks, 100000.0),
        })
        dates_d = pd.date_range("2026-08-20", periods=65, freq="B")
        prices_d = np.linspace(end_p * 0.97, end_p, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 0.99, "high": prices_d * 1.01,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 50000.0),
        })
        s5 = pd.DataFrame({
            "date": dates_w.strftime("%Y-%m-%d"),
            "price": prices,
            "BPS": np.full(n_weeks, 18000.0),
            "PBR": prices / 18000.0,
            "PER": prices / 2500.0,
        })
        return df_w, df_d, s5

    def test_v53_3ref_points_cycle_level_2tier_kill_switch_and_peak_guard(self):
        import pandas as pd
        import calc_reverse_dcf as rdcf

        df_w, df_d, s5 = self._make_cyc_dfs(end_p=42000)
        sh = 18000000.0
        eq = 3240e8
        rows_s3 = []
        for i in range(20):
            yr = 2022 + (i // 4)
            q = f"{(i % 4) + 1}Q"
            rev = (2600e8 if i < 16 else 4500e8)
            op = (420e8 if i < 16 else 800e8)
            ni = op * 0.78
            rows_s3.append({
                "Year": yr, "Quarter": q, "매출액": rev, "영업이익": op,
                "당기순이익": ni, "지배순이익": ni, "자본총계": eq, "지배자본": eq,
                "현재주식수": sh, "BPS": eq / sh, "EPS": ni / sh, "ROE": (ni / eq) * 100.0,
            })
        s3 = pd.DataFrame(rows_s3)
        # Standalone quarterly series: 3Q25 OPM 20.6% -> 3Q26 OPM 19.6% (-1.0%p YoY!) with 2Q->3Q spike (+74.6%)
        s2 = pd.DataFrame([
            {"Year": 2025, "Quarter": "3Q", "매출액": 810e8, "영업이익": 166.8e8, "당기순이익": 130e8, "지배순이익": 130e8, "현재주식수": sh, "EPS": 130e8 / sh},
            {"Year": 2025, "Quarter": "4Q", "매출액": 900e8, "영업이익": 155.0e8, "당기순이익": 120e8, "지배순이익": 120e8, "현재주식수": sh, "EPS": 120e8 / sh},
            {"Year": 2026, "Quarter": "1Q", "매출액": 1150e8, "영업이익": 201.9e8, "당기순이익": 155e8, "지배순이익": 155e8, "현재주식수": sh, "EPS": 155e8 / sh},
            {"Year": 2026, "Quarter": "2Q", "매출액": 992.4e8, "영업이익": 154.6e8, "당기순이익": 122e8, "지배순이익": 122e8, "현재주식수": sh, "EPS": 122e8 / sh},
            {"Year": 2026, "Quarter": "3Q", "매출액": 1379.1e8, "영업이익": 269.9e8, "당기순이익": 198.5e8, "지배순이익": 198.5e8, "현재주식수": sh, "EPS": 198.5e8 / sh},
        ])
        dart_ts = {"source": "mock_v53", "sheet2": s2, "sheet3": s3, "sheet5": s5}
        bench = {"bps": 18000.0, "eps": 3466.0, "pbr": 2.33, "stock_name": "사이클테스트"}

        sec2 = self.bv.compute_section2_value_trap(
            "083450", bench, df_w, dart_ts, 42000,
            sector_type="B", lead_kpi_gate="별도 수주잔고 ≥ 1,000억 & 변동비율 < 60%",
        )
        # 1) 3-reference points (QoQ, YoY standalone with OPM diff, TTM) + data quarter label
        self.assertEqual(sec2["latest_quarter_label"], "2026.3Q")
        self.assertIn("OPM 20.6%→19.6%", sec2["yoy_quarter_summary_str"])
        self.assertLess(sec2["opm_yoy_diff_pctp"], 0.0)
        self.assertIn("TTM 영업이익 YoY", sec2["ttm_summary_str"])
        # 2) Cycle position separated cleanly -> near_peak (not "일시적 사이클 저점"!)
        self.assertEqual(sec2["cycle_level_code"], "near_peak")
        self.assertNotIn("일시적 사이클 저점", sec2["verdict"])
        self.assertIn("고점 부근", sec2["verdict"])
        self.assertGreater(sec2["op_vs_5y_med"], 1.50)
        self.assertGreater(sec2["pbr_5y_pct_rank"], 75.0)
        # 3) 2-tier Kill-Switch smooths +74.6% spike quarter via 2Q average (~212.25 * 0.85 = 180.4, not 229.4!)
        self.assertIn("별도 수주잔고 ≥ 1,000억", sec2["kill_switch_guide"])
        self.assertIn("급등분기 2Q평균 보정", sec2["kill_switch_guide"])
        self.assertLess(sec2["op_kill_floor_eok"], 190.0)
        self.assertGreater(sec2["op_2q_sum_kill_floor_eok"], 350.0)
        # 4) Standalone quarterly OPM score matches korean cycle (3Q OPM 19.57 vs 2Q 15.58 vs 1Q 17.56 -> d1=+3.99, accel=+5.97 -> +15)
        self.assertEqual(sec2["q_opm_score_kc"], 15)

        # 5) Mid-Cycle FCF Reverse DCF computes 3rd column independently
        mc_fcf = sec2["mid_cycle_fcf_est_eok"]
        self.assertIsNotNone(mc_fcf)
        dcf_out = rdcf.analyze_reverse_dcf(
            42000, 17864000, 18430000, 656.2, net_debt_eok=-1188.6,
            norm_fcf_eok=656.2, mid_cycle_fcf_eok=mc_fcf,
        )
        self.assertIsNotNone(dcf_out["mid_cycle_g_ev_pct"])
        self.assertGreater(dcf_out["mid_cycle_g_ev_pct"], dcf_out["implied_g_ev_pct"])

        # 6) Step 3.0 High-Cycle-Level Guard blocks non-overheated ramp-up exemption at near-peak 5Y level + top-quartile 5Y PBR!
        sec8 = {"primary_metric": "PBR", "pbr_min": 0.9, "per_min": 6.0, "pbr_dir": 65.0, "per_dir": 65.0}
        sec3 = self.bv.compute_section3_stock_nature_and_tp1(
            "083450", "사이클테스트", bench, df_w, df_d, sec2, 42000,
            sector_type="B", sec8_res=sec8, distb_shares=17864000,
            tech_snap={"w_swing_grade": "A", "w_swing_score": 76, "w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=-8.0, mid_cycle_g_ev_pct=dcf_out["mid_cycle_g_ev_pct"], dart_ts=dart_ts,
        )
        self.assertTrue(sec3["cycle_peak_level_blocked"])
        self.assertFalse(sec3["is_non_overheated_rampup"])
        self.assertTrue(sec3["is_peak_trap"])
        # Transparent formula label discloses 3Y band, BPS/EPS, and 50%/50% weights + Bear winner
        self.assertIn("3Y", sec3["base_mult_label"])
        self.assertIn("50%", sec3["base_mult_label"])
        self.assertIn("채택", sec3["bear_mult_label"])
        # Sensitivity table populated
        self.assertIn("p50_median_base", sec3["sensitivity"])
        self.assertIn("ev_weighted_a", sec3["sensitivity"])

        # 7) Master Decision Hierarchy & Observable Fundamental Entry Gate in Section 4
        sec4 = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3, anchor_price=42000)
        mdh = sec4["master_decision_hierarchy"]
        self.assertIn("1순위 신규진입", mdh["rule_summary"])
        self.assertTrue(sec4["entry_fundamental_gate"])
        if mdh["ev_upside_a_pct"] < 0 and "추세 보유" in mdh["holder_verdict"]:
            self.assertTrue(mdh["negative_ev_hold_reason"])

    def test_v53_narrative_contradiction_dol_divergence_drift_and_thesis_hygiene(self):
        import ksa_orchestrator as ko

        # 1) Step 1.3 catches var_cost_ratio rising (+3.5%p) vs --var-cost-trend flat
        s13 = self.bv.compute_step1_3_bm_op_slope(
            "083450", "괴리테스트", {},
            sec2_res={"op_yoy_used": 41.5, "qoq_op_pct": 74.6, "curr_roe": 18.0},
            step1_2_res={"capa_util_pct": 75.0, "curr_opm_pct": 17.6},
            sector_type="B", fixed_cost_ratio_pct=25.9, var_cost_ratio_pct=56.4,
            prev_var_cost_ratio_pct=52.9, util_trend="up", var_cost_trend="flat", op_slope="accel",
        )
        self.assertTrue(s13["var_cost_trend_contradiction"])
        self.assertAlmostEqual(s13["var_cost_delta_pctp"], 3.5, places=1)

        # 2) validate_report catches both SSOT contradiction, inline cost-table contradiction, and thesis bloat
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "검증테스트")
            os.makedirs(os.path.join(comp, "2_Translated_DB"))
            os.makedirs(os.path.join(comp, "3_Final_Reports"))
            os.makedirs(os.path.join(comp, "Weekly_Trend"))
            ssot = json.loads(json.dumps(_load(GOLDEN[0])))
            ssot["version"] = "5.3"
            ssot["step1_3_bm_slope"] = {
                "op_slope_base_mult": 1.06, "op_slope_bull_mult": 1.08,
                "var_cost_delta_pctp": 3.5, "var_cost_trend": "flat",
                "var_cost_trend_contradiction": True,
                "var_cost_contradiction_note": "🚨 변동비 상승(+3.5%p) vs flat 불일치",
            }
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump(ssot, f, ensure_ascii=False)
            with open(os.path.join(comp, "3_Final_Reports", "Phase1_Report.md"), "w", encoding="utf-8") as f:
                f.write(
                    f"# 검증테스트 Phase 1 (v5.3)\n> **분석완료일**: 2026-11-27\n\n"
                    "## 1. BM\n## 2. Step 1.2\n## 3. Step 1.5\n"
                    "## 4. 원가 구조 및 Step 1.3\n"
                    "| 원재료(변동비) | 52.9% | 56.4% | 변동비율 보합 방어 |\n"
                    "## 5. Step 1.8\n## 6. Step 3.5\n## 7. 공식\n## 8. Step 2.0\n"
                )
            rows_t = "\n".join(
                f"| H{i} | 가설{i} | QoQ | 근거 | 영업이익 < 229.4억 | 🟢 확증 |" for i in range(1, 9)
            )
            with open(os.path.join(comp, "Weekly_Trend", "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write(
                    "| 가설 ID | 핵심 투자 가설 | QoQ | 근거 | Kill-Switch | 판정 |\n"
                    "| --- | --- | --- | --- | --- | --- |\n" + rows_t + "\n"
                )
            res = vr.validate_company(comp)
            self.assertTrue(any("변동비" in e or "contradiction" in e for e in res.errors), res.errors)
            self.assertTrue(any("active hypotheses" in w for w in res.warns), res.warns)
            self.assertTrue(any("229.4억" in w for w in res.warns), res.warns)

            # 3) Cross-system drift check detects 2026Q2 vs 2026.3Q and B vs S mismatch
            kc_dir = os.path.join(td, "kc_mock", "02_semiconductor", "data")
            os.makedirs(kc_dir)
            with open(os.path.join(kc_dir, "latest_snapshot.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "sector": "02_semiconductor",
                    "display_name": "반도체",
                    "updated_at": "2026-11-15",
                    "stocks": [{"ticker": "083450", "name": "GST", "latest_q": "2026Q2", "swing_score": 52, "swing_grade": "B"}],
                }, f, ensure_ascii=False)
            drift = ko.check_korean_cycle_drift(
                "083450", "GST",
                {"data_quarter": "2026.3Q", "section4": {"w_swing_grade": "S", "w_swing_score": 82}},
                kc_root=os.path.join(td, "kc_mock"),
            )
            self.assertTrue(drift["found"])
            self.assertTrue(drift["quarter_drift"])
            self.assertTrue(drift["grade_drift"])
            self.assertIn("2026.2Q", drift["warning_msg"])
            self.assertIn("2026.3Q", drift["warning_msg"])

    def test_v53_dynamic_swing_signal_and_overvalued_sop_ladder(self):
        import pandas as pd
        import numpy as np
        import ksa_orchestrator as ko

        # Price pulled back below 20W MA (w_disp20 < -5%) & negative MACD hist, but strong DART OPM accel -> no fake '20주선 골든 이격'
        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.concatenate([np.linspace(20000, 50000, 95), np.linspace(50000, 39500, 15)])
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 0.99, "high": prices_w * 1.02,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.full(110, 100000.0),
        })
        dates_d = pd.date_range("2026-08-20", periods=65, freq="B")
        prices_d = np.linspace(45000, 39500, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 0.99, "high": prices_d * 1.01,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 50000.0),
        })
        snap = self.bv.compute_technical_snapshot(
            df_d, df_w, {"op_yoy_used": 60.0, "qoq_op_pct": 70.0, "q_opm_score_kc": 15}
        )
        self.assertEqual(snap["opm_score_mode"], "unified_opm_accel_kc")
        self.assertEqual(snap["opm_pts_used"], 15)
        if snap["w_disp20_pct"] < -3.0:
            self.assertNotIn("20주선 골든 이격", snap["w_swing_signal"])
        if snap["w_vp_dist_pct"] > 30.0:
            self.assertIn("+4점", snap["w_vp_status"])

        # Overvalued SOP table must NOT print current-price 20D MA / 20D POC inside pullback buy2/buy3 conditions
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "2_Translated_DB")
            os.makedirs(db)
            ssot_p = os.path.join(db, "valuation_metrics.json")
            auto_p = os.path.join(db, "auto_tables.md")
            mock_ssot = {
                "anchor_price": 39950,
                "reverse_dcf": {
                    "fcf_eok": 656.2, "norm_fcf_eok": 656.2, "mid_cycle_fcf_eok": 280.0,
                    "wacc": 0.09, "terminal_g": 0.02, "distb_shares": 17864000, "treasury_shares": 566000,
                    "market_cap_distb_eok": 7136.7, "ev_distb_eok": 5948.1, "core_op_ev_eok": 5506.9,
                    "net_debt_eok": -1188.6, "sotp_triggered": False,
                    "implied_g_distb_pct": -4.64, "implied_g_ev_pct": -8.64,
                    "norm_g_distb_pct": -4.64, "norm_g_ev_pct": -8.64,
                    "mid_cycle_g_distb_pct": 12.5, "mid_cycle_g_ev_pct": 8.4,
                },
                "section2": {"is_dual_split": False, "kill_switch_tier1_kpi": "별도 수주잔고 ≥ 1,000억"},
                "section3": {"bear_auto": 18680, "base_auto": 33940, "base_auto_a": 35980, "bull_auto": 49100, "bull_auto_a": 53030, "tp1_price": 49100, "tp1_price_a": 52050, "is_low_vol_box": False},
                "section4": {
                    "is_overvalued": True, "is_value_trap_hold": False, "is_downtrend_hold": False,
                    "buy1": 27150, "buy2": 28850, "buy3": 30550, "avg_buy_price": 28850,
                    "init_stop_pin": 25790, "breakout_trail_pin": 38140,
                    "d_ma20": 41628, "w_ma20": 45082, "poc_low": 39320, "poc_high": 42980,
                    "w_poc_low": 25360, "w_poc_high": 31040, "w_ma120": 28430,
                    "gate1_rr": 0.0, "exec_rr": 1.66, "sop_mode_desc": "눌림목 대기",
                    "entry_fundamental_gate": "관측 조건: 별도 수주잔고 ≥ 1,000억",
                    "master_decision_hierarchy": {
                        "rule_summary": "1순위 신규=가치 | 2순위 기보유=보호핀",
                        "new_entry_verdict": "눌림목 대기", "holder_verdict": "조건부 보유",
                        "negative_ev_hold_reason": "기대값 음수이나 보호핀 준수 조건부 보유",
                    },
                },
            }
            with open(ssot_p, "w", encoding="utf-8") as f:
                json.dump(mock_ssot, f, ensure_ascii=False)
            with open(auto_p, "w", encoding="utf-8") as f:
                f.write("### 📌 [코드 자동 생성 1]\n| a | b |\n")
            ko.append_extended_ssot_tables(ssot_p)
            auto_txt = open(auto_p, encoding="utf-8").read()
            self.assertIn("보고 FCF와 동일", auto_txt)
            self.assertIn("Mid-Cycle 5Y 정상화 FCF", auto_txt)
            self.assertIn("마스터 의사결정 위계", auto_txt)
            self.assertIn("기대값 음수 시 보유 사유", auto_txt)
            self.assertIn("관측 게이트: 별도 수주잔고 ≥ 1,000억", auto_txt)
            self.assertNotIn("20일선 41,628원", auto_txt)


class SsotProvenanceAndSafeInheritanceTests(unittest.TestCase):
    """[v5.3.1] No-Source-No-Boost S-Curve penetration guard + 3-Tier safe SSOT inheritance."""

    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        import ksa_orchestrator as ko
        cls.bv = bv
        cls.ko = ko

    def _empty_prep_args(self, **overrides):
        import types
        base = dict(
            corp_name="테스트기업",
            code=None,
            years=10,
            sector_type=None,
            rerating_date=None,
            base_target=None,
            bull_target=None,
            dart_exposure=None,
            forward_eps=None,
            forward_eps_g=None,
            forward_eps_source=None,
            clear_forward_eps=False,
            expected_dps=None,
            non_op_assets=None,
            net_debt=None,
            distb_shares=0,
            total_shares=0,
            fcf=None,
            norm_fcf=None,
            mid_cycle_fcf=None,
            lead_kpi_gate=None,
            s_curve_phase2=False,
            early_ignition=False,
            no_early_ignition=False,
            no_s_curve=False,
            penetration_pct=None,
            second_penetration_pct=None,
            penetration_source=None,
            bottleneck_grade=None,
            bottleneck_months=None,
            bottleneck_source=None,
            clear_scurve=False,
            fresh_assumptions=False,
            capa_util_pct=None,
            payout_ratio=None,
            tsr_pct=None,
            buyback_cliff=False,
            mezzanine_eok=None,
            mezzanine_pct=None,
            related_party_eok=None,
            listed_parent_sales=False,
            governance_discount=None,
            gov_note=None,
            anchor_price=None,
            shortage_easing=False,
            slope_decel=False,
            policy_headwind=False,
            clear_sell_signals=False,
            bm_core_driver=None,
            fixed_cost_ratio=None,
            var_cost_ratio=None,
            prev_var_cost_ratio=None,
            util_trend=None,
            var_cost_trend=None,
            op_slope=None,
            slope_evidence=None,
            capa_expand=False,
            no_capa_expand=False,
            asp_up=False,
            no_asp_up=False,
            clear_bm_slope=False,
            value_trap=False,
            no_value_trap=False,
            clear_value_trap=False,
        )
        base.update(overrides)
        return types.SimpleNamespace(**base)

    def test_no_source_no_boost_blocks_unsourced_and_generic_penetration(self):
        for bad_src in (None, "", "추정", "N/A", "Global_Trend 80p+ 심층 리포트 검증"):
            with self.subTest(bad_src=bad_src):
                r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
                    "140860", "파크시스템스", {},
                    scurve_override=True,
                    dart_exposure=69.0,
                    penetration_pct=12.5,
                    second_penetration_pct=11.0,
                    bottleneck_grade="S",
                    bottleneck_months=24,
                    capa_util_pct=98.5,
                    penetration_source=bad_src,
                    require_penetration_source=True,
                )
                self.assertEqual(r["penetration_source_status"], "unsourced_blocked")
                self.assertEqual(r["pen_base_boost"], 0.0)
                self.assertEqual(r["pen_bull_boost"], 0.0)
                self.assertFalse(r["is_near_10pct_inflection"])
                self.assertIn("출처 미기재", r["penetration_zone"])
                # Core DART-backed bottleneck S-grade (+5%/+7%) still works independently
                self.assertAlmostEqual(r["total_sc_bn_base_mult"], 1.05)
                self.assertAlmostEqual(r["total_sc_bn_bull_mult"], 1.07)

    def test_cited_penetration_source_grants_zone_a_boost(self):
        r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "140860", "파크시스템스", {},
            scurve_override=True,
            dart_exposure=69.0,
            penetration_pct=12.5,
            second_penetration_pct=11.0,
            bottleneck_grade="S",
            bottleneck_months=24,
            capa_util_pct=98.5,
            penetration_source="Yole 2026 Hybrid Bonding Report p.14",
            require_penetration_source=True,
        )
        self.assertEqual(r["penetration_source_status"], "cited_source")
        self.assertEqual(r["penetration_source"], "Yole 2026 Hybrid Bonding Report p.14")
        self.assertAlmostEqual(r["pen_base_boost"], 0.12)
        self.assertAlmostEqual(r["pen_bull_boost"], 0.16)
        self.assertAlmostEqual(r["total_sc_bn_base_mult"], 1.17)
        self.assertAlmostEqual(r["total_sc_bn_bull_mult"], 1.23)

    def test_verified_db_whitelist_removed_uses_core_bottleneck_only(self):
        # v5.3.2: VERIFIED_BOTTLENECK_AND_KGOV_DB hardcoded penetration estimates are purged to 0.0%
        # and no longer bypass No-Source-No-Boost; DART-backed S-grade bottleneck uses core_bottleneck_only_mode.
        r = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "064760", "티씨케이", {},
            capa_util_pct=96.4,
            require_penetration_source=True,
        )
        self.assertEqual(r["penetration_pct"], 0.0)
        self.assertEqual(r["second_penetration_pct"], 0.0)
        self.assertEqual(r["penetration_source_status"], "none")
        self.assertEqual(r["pen_base_boost"], 0.0)
        self.assertEqual(r["pen_bull_boost"], 0.0)
        self.assertFalse(r["is_near_10pct_inflection"])
        self.assertTrue(r["core_bottleneck_only_mode"])
        self.assertAlmostEqual(r["bn_base_bonus"], 0.08)
        self.assertAlmostEqual(r["bn_bull_bonus"], 0.10)

    def test_pdf_citation_laundering_and_missing_page_blocked(self):
        # v5.3.2: Citing a real local PDF page that lacks the claimed numbers (or omitting p.N) MUST be blocked!
        r_no_pg = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "093520", "매커스", {},
            scurve_override=True,
            dart_exposure=82.0,
            penetration_pct=22.0,
            second_penetration_pct=14.0,
            penetration_source="26.09.29.LS증권.AI병목의 전이.pdf",
            require_penetration_source=True,
        )
        self.assertEqual(r_no_pg["penetration_source_status"], "pdf_page_missing_blocked")
        self.assertEqual(r_no_pg["pen_base_boost"], 0.0)
        self.assertEqual(r_no_pg["pen_bull_boost"], 0.0)

        r_vdb_only = self.bv.compute_step1_2_scurve_bottleneck_matrix(
            "058470", "리노공업", {},
            scurve_override=True,
            dart_exposure=85.0,
            penetration_pct=28.5,
            second_penetration_pct=12.0,
            penetration_source="VERIFIED_DB",
            require_penetration_source=True,
        )
        self.assertEqual(r_vdb_only["penetration_source_status"], "unsourced_blocked")
        self.assertEqual(r_vdb_only["pen_base_boost"], 0.0)

        # Synthetic local PDF cross-check using a temporary PDF file
        import tempfile
        try:
            import pymupdf as _fitz
        except Exception:
            import fitz as _fitz
        with tempfile.TemporaryDirectory() as td:
            pdf_path = os.path.join(td, "sample_report.pdf")
            doc = _fitz.open()
            p1 = doc.new_page()
            p1.insert_text((72, 72), "Semiconductor value chain list: TCK, Hana Materials")
            p2 = doc.new_page()
            p2.insert_text((72, 72), "HBM penetration rate reached 12.5% in 2026E.")
            doc.save(pdf_path)
            doc.close()

            orig_locate = self.bv._locate_local_pdf
            try:
                self.bv._locate_local_pdf = lambda fn, corp_name=None: pdf_path if "sample_report.pdf" in fn else None
                # Page 1 has no penetration numbers -> MUST fail as pdf_mismatch_blocked
                ok1, st1, _m1, _c1 = self.bv.verify_penetration_source_against_pdf(
                    "sample_report.pdf p.1 / VERIFIED_DB", 28.5, 12.0
                )
                self.assertFalse(ok1)
                self.assertEqual(st1, "pdf_mismatch_blocked")

                # Page 2 actually contains 12.5% + penetration keyword -> MUST pass as pdf_verified
                ok2, st2, _m2, cl2 = self.bv.verify_penetration_source_against_pdf(
                    "sample_report.pdf p.2", 12.5, 0.0
                )
                self.assertTrue(ok2)
                self.assertEqual(st2, "pdf_verified")
                self.assertEqual(cl2, "sample_report.pdf p.2")
            finally:
                self.bv._locate_local_pdf = orig_locate

    def test_resolve_prep_inheritance_blocks_laundered_pdf_citation(self):
        # Legacy SSOT with laundered PDF citation lacking page number MUST be auto-cleared on next prep
        laundered_ssot = {
            "stock_code": "093520",
            "corp_name": "매커스",
            "generated_at": "2026-12-01 10:00:00",
            "step1_2_bottleneck": {
                "penetration_pct": 22.0,
                "second_penetration_pct": 14.0,
                "penetration_source": "26.09.29.LS증권.AI병목의 전이.pdf",
                "penetration_source_status": "cited_source",
                "bottleneck_grade": "A",
                "bottleneck_lead_time_months": 24,
            },
            "input_params": {
                "code": "093520",
                "penetration_source": "26.09.29.LS증권.AI병목의 전이.pdf",
            },
        }
        resolved, prov = self.ko.resolve_prep_inheritance(self._empty_prep_args(), laundered_ssot, today_str="2026-12-03")
        self.assertEqual(resolved["penetration_pct"], 0.0)
        self.assertEqual(resolved["second_penetration_pct"], 0.0)
        self.assertIsNone(resolved["penetration_source"])
        self.assertTrue(any("penetration_pct" in b["field"] for b in prov["blocked_unsourced"]))

    def test_validator_rejects_verified_db_and_missing_page_pdf_boost(self):
        d = _load(GOLDEN[0])
        d["step1_2_bottleneck"]["penetration_pct"] = 28.5
        d["step1_2_bottleneck"]["second_penetration_pct"] = 12.0
        d["step1_2_bottleneck"]["pen_base_boost"] = 0.11
        d["step1_2_bottleneck"]["pen_bull_boost"] = 0.14
        d["step1_2_bottleneck"]["penetration_source_status"] = "verified_db"
        res1 = vr.Result("vdb_reject")
        vr.check_ssot(d, res1)
        self.assertTrue(any("VERIFIED_DB whitelist removed" in e for e in res1.errors), res1.errors)

        d["step1_2_bottleneck"]["penetration_source_status"] = "cited_source"
        d["step1_2_bottleneck"]["penetration_source"] = "26.09.29.LS증권.AI병목의 전이.pdf"
        res2 = vr.Result("pdf_no_pg_reject")
        vr.check_ssot(d, res2)
        self.assertTrue(any("pdf_page_missing_blocked" in e for e in res2.errors), res2.errors)

    def test_resolve_prep_inheritance_blocks_legacy_unsourced_penetration(self):
        # Exact reproduction of Park Systems legacy unsourced 12.5%/11.0% SSOT
        legacy_ssot = {
            "stock_code": "140860",
            "generated_at": "2026-11-26 12:56:42",
            "reverse_dcf": {"distb_shares": 6959874, "total_shares": 7002469, "fcf_eok": -539.7, "norm_fcf_eok": 209.1, "net_debt_eok": -301.3},
            "step1_2_bottleneck": {
                "penetration_pct": 12.5,
                "second_penetration_pct": 11.0,
                "bottleneck_grade": "S",
                "bottleneck_lead_time_months": 24,
                "capa_util_pct": 98.51,
            },
            "input_params": {
                "code": "140860",
                "sector_type": "B",
                "sc_override": True,
                "fixed_cost_ratio": 54.6,
                "var_cost_ratio": 33.5,
            },
        }
        resolved, prov = self.ko.resolve_prep_inheritance(self._empty_prep_args(), legacy_ssot, today_str="2026-12-03")
        # Tier B unsourced penetration MUST be blocked and reset to 0.0%
        self.assertEqual(resolved["penetration_pct"], 0.0)
        self.assertEqual(resolved["second_penetration_pct"], 0.0)
        self.assertIsNone(resolved["penetration_source"])
        self.assertTrue(any("penetration_pct" in b["field"] for b in prov["blocked_unsourced"]))
        # Tier A DART financial facts MUST stay intact
        self.assertEqual(resolved["distb_shares"], 6959874)
        self.assertAlmostEqual(resolved["fcf"], -539.7)
        self.assertAlmostEqual(resolved["fixed_cost_ratio"], 54.6)

    def test_resolve_prep_inheritance_keeps_cited_penetration_and_flags_stale_90d(self):
        cited_ssot = {
            "stock_code": "140860",
            "generated_at": "2026-06-01 10:00:00",
            "step1_2_bottleneck": {
                "penetration_pct": 12.5,
                "second_penetration_pct": 0.0,
                "penetration_source": "Yole 2026 Hybrid Bonding Report p.14",
                "penetration_source_status": "cited_source",
                "bottleneck_grade": "S",
                "bottleneck_lead_time_months": 24,
            },
            "input_params": {
                "code": "140860",
                "penetration_source": "Yole 2026 Hybrid Bonding Report p.14",
                "forward_eps": 4750.0,
                "forward_eps_source": "FnGuide 컨센서스 26.06.01",
            },
            "ssot_provenance": {
                "fields": {
                    "penetration_pct": {"set_at": "2026-06-01"},
                    "forward_eps": {"set_at": "2026-06-01"},
                }
            },
        }
        resolved, prov = self.ko.resolve_prep_inheritance(self._empty_prep_args(), cited_ssot, today_str="2026-12-03")
        self.assertEqual(resolved["penetration_pct"], 12.5)
        self.assertEqual(resolved["penetration_source"], "Yole 2026 Hybrid Bonding Report p.14")
        self.assertEqual(prov["blocked_unsourced"], [])
        self.assertTrue(any("penetration_pct" in w and "185일" in w for w in prov["stale_warnings"]), prov["stale_warnings"])
        self.assertTrue(any("forward_eps" in w and "185일" in w for w in prov["stale_warnings"]), prov["stale_warnings"])

    def test_explicit_off_clear_and_fresh_assumptions_switches(self):
        old_ssot = {
            "stock_code": "140860",
            "generated_at": "2026-11-26 12:00:00",
            "reverse_dcf": {"distb_shares": 6959874, "fcf_eok": 200.0, "net_debt_eok": -300.0},
            "step1_2_bottleneck": {
                "penetration_pct": 12.5,
                "penetration_source": "Yole 2026 p.14",
                "penetration_source_status": "cited_source",
                "bottleneck_grade": "S",
                "bottleneck_lead_time_months": 24,
            },
            "input_params": {
                "code": "140860",
                "sector_type": "B",
                "sc_override": True,
                "early_ignition": True,
                "forward_eps": 4750.0,
                "forward_eps_g": 18.0,
                "op_slope": "accel",
                "capa_expand": True,
                "asp_up": True,
                "fixed_cost_ratio": 54.6,
                "var_cost_ratio": 33.5,
            },
        }
        # Individual OFF switches must unset sticky booleans without wiping unrelated fields
        res_off, _ = self.ko.resolve_prep_inheritance(
            self._empty_prep_args(no_early_ignition=True, no_capa_expand=True, no_asp_up=True),
            old_ssot,
            today_str="2026-12-03",
        )
        self.assertFalse(res_off["early_ignition"])
        self.assertFalse(res_off["capa_expand"])
        self.assertFalse(res_off["asp_up"])
        self.assertEqual(res_off["forward_eps"], 4750.0)

        # --fresh-assumptions clears ALL Tier B/C subjective assumptions while keeping Tier A DART SSOT
        res_fresh, prov_fresh = self.ko.resolve_prep_inheritance(
            self._empty_prep_args(fresh_assumptions=True),
            old_ssot,
            today_str="2026-12-03",
        )
        self.assertTrue(prov_fresh["fresh_assumptions"])
        self.assertEqual(res_fresh["penetration_pct"], 0.0)
        self.assertIsNone(res_fresh["sc_override"])
        self.assertFalse(res_fresh["early_ignition"])
        self.assertIsNone(res_fresh["bottleneck_grade"])
        self.assertIsNone(res_fresh["forward_eps"])
        self.assertIsNone(res_fresh["op_slope"])
        self.assertFalse(res_fresh["capa_expand"])
        self.assertFalse(res_fresh["asp_up"])
        # Tier A preserved!
        self.assertEqual(res_fresh["distb_shares"], 6959874)
        self.assertAlmostEqual(res_fresh["fixed_cost_ratio"], 54.6)

    def test_validator_rejects_unsourced_penetration_boost_in_v531_ssot(self):
        d = _load(GOLDEN[0])
        d["ssot_provenance"] = {"schema_version": "5.3.1", "blocked_unsourced": [], "stale_warnings": []}
        d["step1_2_bottleneck"]["penetration_pct"] = 12.5
        d["step1_2_bottleneck"]["pen_base_boost"] = 0.12
        d["step1_2_bottleneck"]["pen_bull_boost"] = 0.16
        d["step1_2_bottleneck"]["penetration_source_status"] = "unsourced_blocked"
        res = vr.Result("unsourced_test")
        vr.check_ssot(d, res)
        self.assertTrue(any("unsourced_blocked" in e for e in res.errors), res.errors)

    def test_diff_summary_and_digest_surface_provenance_audit(self):
        new_ssot = {
            "anchor_price": 195900,
            "data_quarter": "2026.2Q",
            "step1_2_bottleneck": {
                "penetration_pct": 0.0,
                "second_penetration_pct": 0.0,
                "penetration_source_status": "none",
                "pen_base_boost": 0.0,
                "pen_bull_boost": 0.0,
                "capa_util_pct": 98.5,
                "bottleneck_grade": "S",
                "bottleneck_lead_time_months": 24,
            },
            "step1_3_bm_slope": {"bm_core_driver": "테스트", "guardrail_summary": "정상"},
            "ssot_provenance": {
                "blocked_unsourced": [
                    {"field": "penetration_pct/second_penetration_pct", "old_value": "12.5% / 11.0%", "new_value": "0.0% / 0.0%", "reason": "출처 미기재 차단"}
                ],
                "stale_warnings": ["`forward_eps=4750.0` (2026-06-01 설정, 185일 경과)"],
                "missing_source_warnings": [],
                "inherited_assumptions": [],
            },
        }
        md = self.ko.format_ssot_comparison_table({}, new_ssot, "파크시스템스")
        self.assertIn("전방 침투율 / 출처 (Step 1.2)", md)
        self.assertIn("Provenance Audit v5.3.1", md)
        self.assertIn("12.5% / 11.0%", md)
        self.assertIn("185일 경과", md)


class TestV54DeepResearchAndAntiBias(unittest.TestCase):
    """v5.4 Zero-Cost Deep Research Prompt Builder, Official E/F Sectors, Claim Verification, and Anti-Bias Suite."""

    def setUp(self):
        import backtest_valuation as bv
        import ksa_orchestrator as ko
        from deep_research import anti_bias, ingest, prompt_builder

        self.bv = bv
        self.ko = ko
        self.pb = prompt_builder
        self.ing = ingest
        self.ab = anti_bias

    def _make_sample_dfs(self):
        import numpy as np
        import pandas as pd

        dates_w = pd.date_range("2023-01-06", periods=160, freq="W-FRI")
        df_w = pd.DataFrame(
            {
                "open": np.linspace(30000, 42000, 160),
                "high": np.linspace(31000, 43500, 160),
                "low": np.linspace(29000, 40500, 160),
                "close": np.linspace(30000, 42000, 160),
                "volume": np.full(160, 120000.0),
            },
            index=dates_w,
        )
        dates_d = pd.date_range("2026-06-01", periods=120, freq="B")
        df_d = pd.DataFrame(
            {
                "open": np.linspace(38000, 42000, 120),
                "high": np.linspace(39000, 43000, 120),
                "low": np.linspace(37000, 41000, 120),
                "close": np.linspace(38000, 42000, 120),
                "volume": np.full(120, 25000.0),
            },
            index=dates_d,
        )
        return df_w, df_d

    def test_official_sectors_e_financial_and_f_pharma_valuation_formulas(self):
        df_w, df_d = self._make_sample_dfs()
        bench_fin = {"bps": 70000.0, "eps": 7000.0, "pbr": 0.65, "per": 6.5}
        sec2_low_roe = {
            "curr_bps_used": 70000.0,
            "curr_eps_used": 3500.0,
            "curr_roe": 5.0,
            "pbr_3y_p20": 0.50,
            "pbr_3y_p65": 1.10,
            "pbr_3y_p90": 1.35,
            "per_3y_p20": 5.0,
            "per_3y_p65": 8.0,
            "per_3y_p90": 10.0,
            "is_type_b": False,
        }
        sec8 = {"primary_metric": "PBR", "pbr_dir": 65.0, "per_dir": 65.0, "pbr_min": 0.45, "per_min": 4.5}

        # Sector E (Financial): 70% PBR / 30% PER + low-ROE (<6%) & low-TSR (<20%) caps Base PBR p65 at 0.85x
        res_fin = self.bv.compute_section3_stock_nature_and_tp1(
            "016360",
            "금융테스트증권",
            {"bps": 70000.0, "eps": 3500.0},
            df_w,
            df_d,
            sec2_low_roe,
            45500.0,
            sector_type="E",
            sec8_res=sec8,
            step1_8_res={"tsr_pct": 15.0, "payout_ratio_pct": 18.0, "kgov_mult": 1.0},
        )
        self.assertIn("[금융PBR-ROE]", res_fin["base_mult_label"])
        self.assertIn("70%", res_fin["base_mult_label"])
        self.assertIn("저ROE·저환원 PBR캡", res_fin["base_mult_label"])
        self.assertEqual(res_fin["step1_3_bm_slope"]["sector_type"], "E")
        self.assertFalse(res_fin["step1_3_bm_slope"]["is_mfg_precision_mode"])

        # Sector F (Pharma/Bio): weights cash earnings PER (65%) > PBR (35%) and marks unverified pipeline as 0-won isolated call option
        sec2_bio = dict(sec2_low_roe, curr_roe=12.0, curr_eps_used=4000.0)
        res_bio = self.bv.compute_section3_stock_nature_and_tp1(
            "234080",
            "제약바이오테스트",
            {"bps": 25000.0, "eps": 4000.0},
            df_w,
            df_d,
            sec2_bio,
            32000.0,
            sector_type="F",
            sec8_res={"primary_metric": "PER", "pbr_dir": 60.0, "per_dir": 68.0, "pbr_min": 0.9, "per_min": 7.0},
        )
        self.assertIn("[제약·바이오]", res_bio["base_mult_label"])
        self.assertIn("65%", res_bio["base_mult_label"])
        self.assertIn("임상 Base Rate", res_bio["sc_reason"])

    def test_prompt_builder_7_archetypes_no_semi_bias_and_lint_gate(self):
        sr = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "Stock_Research")
        sr = os.path.abspath(sr)
        if os.path.isdir(os.path.join(sr, "LG생활건강")):
            r_lg = self.pb.build_prompt("LG생활건강", os.path.join(sr, "LG생활건강"), "p1")
            self.assertEqual(r_lg["modules"], ["D"])
            self.assertEqual(r_lg["lint"]["errors"], [])
            for semi_word in ("웨이퍼", "TSMC", "식각"):
                self.assertNotIn(semi_word, r_lg["prompt"])
            self.assertIn("### 부록 A. 주장 원장", r_lg["prompt"])
            self.assertIn("Custom Gem을 선택하지 말고", r_lg["prompt"])

        if os.path.isdir(os.path.join(sr, "삼성증권")):
            r_sec = self.pb.build_prompt("삼성증권", os.path.join(sr, "삼성증권"), "p1")
            self.assertIn("E", r_sec["modules"])
            self.assertIn("NCR", r_sec["prompt"])
            self.assertNotIn("웨이퍼", r_sec["prompt"])

        if os.path.isdir(os.path.join(sr, "JW생명과학")):
            r_jw = self.pb.build_prompt("JW생명과학", os.path.join(sr, "JW생명과학"), "p1")
            self.assertIn("F", r_jw["modules"])
            self.assertIn("ClinicalTrials.gov", r_jw["prompt"])

        if os.path.isdir(os.path.join(sr, "티씨케이")):
            r_tck_p2 = self.pb.build_prompt("티씨케이", os.path.join(sr, "티씨케이"), "p2")
            self.assertEqual(r_tck_p2["lint"]["errors"], [])
            # 0-byte PDF warning must be surfaced
            self.assertTrue(any("0바이트" in w or "0B" in w for w in r_tck_p2["lint"]["warnings"]))

        # Bias Lint MUST reject judgmental words & internal price injection in --focus, and stop when archetype is unresolved
        with tempfile.TemporaryDirectory() as td:
            r_unresolved = self.pb.build_prompt("미상신규기업", td, "p1")
            self.assertTrue(any("아키타입 미정" in e for e in r_unresolved["lint"]["errors"]))

            r_biased = self.pb.build_prompt(
                "미상신규기업",
                td,
                "p1",
                archetype="C",
                focus="독점 플랫폼 수혜로 목표주가 85,000원 텐배거 달성 가능성",
            )
            errs = " ".join(r_biased["lint"]["errors"])
            self.assertIn("판단어 주입", errs)
            self.assertIn("내부 가격 유출", errs)
            self.assertIn("매매 규칙 유출", errs)

    def test_dr_ingest_claim_verification_and_ssot_penetration_gate(self):
        from datetime import datetime

        with tempfile.TemporaryDirectory() as td:
            comp_dir = os.path.join(td, "테스트소재")
            inbox = os.path.join(comp_dir, "1_Raw_Data", "deep_research")
            os.makedirs(inbox, exist_ok=True)
            os.makedirs(os.path.join(comp_dir, "2_Translated_DB"), exist_ok=True)

            sample_dr = """# Deep Research 결과
### 부록 A. 주장 원장
| ID | 주장(한 문장) | 수치 | 단위 | 기준시점 | 원천 기관/문서명 | 발행일 | URL | 1차/2차 | 방향(+/−/중립) |
|---|---|---|---|---|---|---|---|---|---|
| C1 | 글로벌 시장(TAM 출하량 기준, 2026년 기준) 전방 침투율은 12.5%다 | 12.5 | % | 2026년 기준 | SEMI 공식 통계 | 2026-10-01 | https://www.semi.org/en/report-2026 | 1차 | + |
| C2 | 전방 침투율이 14.0%라고 언급됨(분모 미명시 블로그) | 14.0 | % | 2026 | 네이버블로그 | 2026-11-01 | https://blog.naver.com/post/123 | 2차 | + |
| C3 | 2026년 3분기 영업이익이 900억 원을 기록했다 | 900 | 억 | 2026.3Q | 언론기사 | 2026-11-20 | https://www.hankyung.com/article/1 | 2차 | + |
| C4 | 회사 뉴스룸이 글로벌 시장 규모 전망치를 50% CAGR로 제시했다 | 50 | % | 2026 | 삼성 뉴스룸 | 2026-10-15 | https://news.samsung.com/kr/forecast | 1차 | + |

### 부록 B. 반대 증거 목록
- 중국 로컬 경쟁사의 이원화 Qual 통과 공시 확인 (SEMI, 2026-11-01, https://www.semi.org/en/risk-dual-vendor)
"""
            dr_file = os.path.join(inbox, "DR_P1_20261217.md")
            with open(dr_file, "w", encoding="utf-8") as f:
                f.write(sample_dr)

            ssot = {
                "corp_name": "테스트소재",
                "data_quarter": "2026.3Q",
                "section2": {
                    "curr_rev_ttm_eok": 2000.0,
                    "curr_op_ttm_eok": 400.0,
                    "qoq_summary_str": "매출액 480억→520억 / 영업이익 95억→110억",
                },
            }
            # Pre-populate URL cache so C1 spot-check confirms "12.5" in primary Tier-A source without network
            work_dir = os.path.join(comp_dir, "2_Translated_DB", "deep_research")
            os.makedirs(work_dir, exist_ok=True)
            with open(os.path.join(work_dir, "url_fetch_cache.json"), "w", encoding="utf-8") as cf:
                json.dump(
                    {
                        "https://www.semi.org/en/report-2026": {
                            "at": datetime.now().isoformat(timespec="seconds"),
                            "status": 200,
                            "ok": True,
                            "text": "SEMI 2026 market TAM shipment penetration reached 12.5% globally.",
                        }
                    },
                    cf,
                )

            res = self.ing.ingest_company(comp_dir, "테스트소재", ssot, offline=False)
            by_id = {c["id"].split("-")[-1]: c for c in res["claims"]}
            self.assertEqual(by_id["C1"]["tier"], "A")
            self.assertEqual(by_id["C1"]["verdict"], "Verified")
            self.assertEqual(by_id["C2"]["tier"], "C")
            self.assertEqual(by_id["C2"]["verdict"], "Unverified")
            # C3 claims 2026.3Q OP = 900억 vs DART actual 110억 -> Contradicted!
            self.assertEqual(by_id["C3"]["verdict"], "Contradicted")
            # C4 self-issuer market forecast -> downgraded from A to B!
            self.assertEqual(by_id["C4"]["tier"], "B")
            self.assertTrue(by_id["C4"].get("conflict_downgraded"))

            # Verify DR:<ID> gate inside verify_penetration_source_against_pdf
            c1_full_id = by_id["C1"]["id"]
            c2_full_id = by_id["C2"]["id"]
            with unittest.mock.patch.object(self.bv, "STOCK_RESEARCH_ROOT", td):
                ok1, st1, _, _ = self.bv.verify_penetration_source_against_pdf(
                    f"DR:{c1_full_id}", 12.5, 0.0, corp_name="테스트소재"
                )
                self.assertTrue(ok1)
                self.assertEqual(st1, "dr_verified")

                # Number mismatch (claiming 17.0% using C1=12.5%) must be blocked!
                ok_mis, st_mis, _, _ = self.bv.verify_penetration_source_against_pdf(
                    f"DR:{c1_full_id}", 17.0, 0.0, corp_name="테스트소재"
                )
                self.assertFalse(ok_mis)
                self.assertEqual(st_mis, "dr_mismatch_blocked")

                # Unverified Tier-C claim C2 must be blocked!
                ok2, st2, _, _ = self.bv.verify_penetration_source_against_pdf(
                    f"DR:{c2_full_id}", 14.0, 0.0, corp_name="테스트소재"
                )
                self.assertFalse(ok2)
                self.assertEqual(st2, "dr_unverified_blocked")

            # Validator must fail if Phase1/Phase3 cites Unverified DR claim C2
            rpt_dir = os.path.join(comp_dir, "3_Final_Reports")
            os.makedirs(rpt_dir, exist_ok=True)
            with open(os.path.join(rpt_dir, "Phase3_DCF.md"), "w", encoding="utf-8") as f3:
                f3.write(f"# 🎯 Phase 3 (v5.3)\n> **분석완료일**: 2026-12-17\n레드팀 안전핀 근거 DR:{c2_full_id} 인용\n")
            vres = vr.Result("dr_misuse")
            vr.check_reports(comp_dir, {"version": "5.3"}, vres)
            self.assertTrue(any(c2_full_id in e for e in vres.errors), vres.errors)

    def test_blind_2pass_44kb_limit_ttl_expiry_and_prediction_dampening(self):
        with tempfile.TemporaryDirectory() as td:
            comp_dir = os.path.join(td, "블라인드기업")
            os.makedirs(os.path.join(comp_dir, "2_Translated_DB"), exist_ok=True)
            os.makedirs(os.path.join(comp_dir, "Weekly_Trend"), exist_ok=True)
            os.makedirs(os.path.join(comp_dir, "3_Final_Reports"), exist_ok=True)

            with open(os.path.join(comp_dir, "2_Translated_DB", "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write("### 📌 [코드 자동 생성 1]\n| 항목 | 값 |\n|---|---|\n| 주가 | 10,000원 |\n")
            with open(os.path.join(comp_dir, "Weekly_Trend", "thesis_log.md"), "w", encoding="utf-8") as f:
                f.write("## 🔥 활성 핵심 독립 가설\n| 가설 ID | 핵심 투자 가설 | 3기준점 | 근거 | 반증 Kill-Switch | 상태 |\n|---|---|---|---|---|---|\n| **H1** | 비밀과거가설문구_절대노출금지 | - | - | 영업이익 < 50억 | `[유지]` |\n")
            # Write oversized 90KB verbatim_extracts.md to test 44KB single-read cap
            with open(os.path.join(comp_dir, "2_Translated_DB", "verbatim_extracts.md"), "w", encoding="utf-8") as f:
                f.write(("원문 발췌 테스트 문장입니다.\n" * 2600))

            blind_p = self.ko.build_ai_prep_digest(comp_dir, "블라인드기업", blind=True)
            self.assertTrue(blind_p.endswith("ai_prep_digest_blind.md"))
            self.assertLessEqual(os.path.getsize(blind_p), 46_000)
            blind_txt = open(blind_p, encoding="utf-8").read()
            self.assertNotIn("비밀과거가설문구_절대노출금지", blind_txt)

            compact_p = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_compact.md")
            self.assertLessEqual(os.path.getsize(compact_p), 46_000)
            mem_p = os.path.join(comp_dir, "2_Translated_DB", "ai_prep_digest_memory.md")
            self.assertIn("비밀과거가설문구_절대노출금지", open(mem_p, encoding="utf-8").read())

            # Unfilled blind_judgment.md must fail validate_report; filled without [블라인드 대조표] in Phase 2 must also fail!
            with open(os.path.join(comp_dir, "3_Final_Reports", "Phase2_Story.md"), "w", encoding="utf-8") as p2f:
                p2f.write("# 📖 Phase 2 (v5.4)\n> **분석완료일**: 2026-12-17\n## 1. 본문\n")
            vr1 = vr.Result("blind_unfilled")
            vr.check_reports(comp_dir, {"version": "5.4"}, vr1)
            self.assertTrue(any("blind_judgment.md" in e for e in vr1.errors))

            with open(os.path.join(comp_dir, "2_Translated_DB", "blind_judgment.md"), "w", encoding="utf-8") as bjf:
                bjf.write("# Pass 1 완료\n1. 본업 동력: 수주 증가\n")
            vr2 = vr.Result("blind_no_table")
            vr.check_reports(comp_dir, {"version": "5.4"}, vr2)
            self.assertTrue(any("블라인드 대조표" in e for e in vr2.errors))

            with open(os.path.join(comp_dir, "3_Final_Reports", "Phase2_Story.md"), "a", encoding="utf-8") as p2f:
                p2f.write("\n## 4. [블라인드 대조표] Pass 1 독립 판단 vs 기존 가설 차이 조정\n- H1 유지 [S]\n")
            vr3 = vr.Result("blind_ok")
            vr.check_reports(comp_dir, {"version": "5.4"}, vr3)
            self.assertFalse(any("블라인드" in e for e in vr3.errors))

            # Pre-registration scoring: 2 missed quarters (<50% hit rate) -> dampen_model_a = True -> steps down strong_accel to accel!
            self.ab.register_or_score_predictions(
                comp_dir, "블라인드기업", {}, explicit_quarter="2026.2Q", pred_rev_base=500.0, pred_op_base=100.0, pred_op_bear=85.0
            )
            self.ab.register_or_score_predictions(
                comp_dir,
                "블라인드기업",
                {"data_quarter": "2026.2Q", "section2": {"qoq_summary_str": "매출액 400억→410억 / 영업이익 60억→40억"}},
                auto_draft=False,
            )
            self.ab.register_or_score_predictions(
                comp_dir, "블라인드기업", {}, explicit_quarter="2026.3Q", pred_rev_base=550.0, pred_op_base=110.0, pred_op_bear=90.0
            )
            scored_data = self.ab.register_or_score_predictions(
                comp_dir,
                "블라인드기업",
                {"data_quarter": "2026.3Q", "section2": {"qoq_summary_str": "매출액 410억→420억 / 영업이익 40억→45억"}},
                auto_draft=False,
            )
            self.assertTrue(scored_data["stats"]["dampen_model_a"])
            self.assertEqual(scored_data["stats"]["hit_rate_pct"], 0.0)

            with unittest.mock.patch.object(self.ko, "STOCK_RESEARCH_ROOT", td):
                import types

                args = types.SimpleNamespace(corp_name="블라인드기업", code="123456", op_slope="strong_accel")
                resolved, prov = self.ko.resolve_prep_inheritance(args, {"stock_code": "123456"}, today_str="2026-12-17")
                self.assertEqual(resolved["op_slope"], "accel")
                self.assertTrue(any("사전예측 적중률 보정" in w for w in prov["stale_warnings"]))


class SemiCapexCycleOptInTests(unittest.TestCase):
    """
    [v5.4.1 Regression Suite] Explicit Opt-In Semiconductor Fab 6-Stage CAPEX Cycle Module:
      1) Non-semiconductor default OFF: 0 master-report parses, 100% identical outputs & zero SSOT/briefing pollution.
      2) Opt-in `--semi-capex` + `expand`: No-Source-No-Boost (without evidence -> 0% boost), with evidence -> bounded boost
         with Step 1.3 overlap absorption & combined cap (1.12/1.15), plus 3-layer Anti-Peak-Out overheating 50% cut / 0% block.
      3) Opt-in `--semi-capex` + `decel` / `peak_warn`: Model A downward discount + Track 2 blocked + Model B 100% immutable.
      4) Real HTML master report auto-parsing for GST (`Stage 2`, `Tier 1 코어`, 2nd-cycle lead-time, mega-fab gates,
         6-stage rotation rejection, macro warnings) + `--clear-capex-cycle` complete reversion + validator 4-point checks.
    """

    @classmethod
    def setUpClass(cls):
        import backtest_valuation as bv
        import ksa_orchestrator as ko
        cls.bv = bv
        cls.ko = ko

    def _make_sample_frames(self, start_p=30000, end_p=42000):
        import pandas as pd
        import numpy as np
        dates_w = pd.date_range("2024-01-05", periods=110, freq="W-FRI")
        prices_w = np.linspace(start_p, end_p, 110)
        df_w = pd.DataFrame({
            "date": dates_w, "open": prices_w * 0.99, "high": prices_w * 1.02,
            "low": prices_w * 0.98, "close": prices_w, "vol": np.full(110, 50000.0),
        })
        dates_d = pd.date_range("2026-06-01", periods=65, freq="B")
        prices_d = np.linspace(end_p * 0.95, end_p, 65)
        df_d = pd.DataFrame({
            "date": dates_d, "open": prices_d * 0.99, "high": prices_d * 1.01,
            "low": prices_d * 0.98, "close": prices_d, "vol": np.full(65, 10000.0),
        })
        return df_w, df_d

    def _base_inputs(self):
        bench = {"bps": 20000.0, "eps": 3000.0, "pbr": 2.0, "stock_name": "TESTSEMI"}
        sec2 = {
            "is_type_b": False, "curr_bps_used": 20000.0, "curr_eps_used": 3000.0,
            "mid_cycle_eps": 2400.0, "mid_cycle_roe": 15.0, "curr_roe": 16.0,
            "qoq_op_pct": 18.0, "op_yoy_used": 25.0,
            "per_3y_p20": 7.0, "per_3y_mean": 11.0, "per_3y_p65": 13.0, "per_3y_p90": 17.0,
            "pbr_3y_p20": 1.1, "pbr_3y_mean": 1.6, "pbr_3y_p65": 1.9, "pbr_3y_p90": 2.7,
            "controlling_ratio_pct": 99.0, "qoq_summary_str": "QoQ +18%", "qoq_eps_detail": "OK",
            "kill_switch_guide": "OP < 100억", "latest_quarter_label": "2026.3Q",
        }
        sec8 = {"primary_metric": "PBR", "pbr_min": 0.9, "per_min": 5.0, "pbr_dir": 65.0, "per_dir": 65.0}
        tech_ok = {"w_swing_grade": "A", "w_swing_score": 76, "w_mfi14": 55.0, "w_mfi14_12w_max": 62.0}
        return bench, sec2, sec8, tech_ok

    def test_1_non_semiconductor_default_off_zero_parses_and_zero_pollution(self):
        import types
        df_w, df_d = self._make_sample_frames()
        bench, sec2, sec8, tech_ok = self._base_inputs()
        before_calls = self.bv.SEMI_CAPEX_PARSE_CALLS

        # 1) Direct engine call without semi_capex_params
        res_off = self.bv.compute_step1_3b_semi_capex_cycle("013030", "하이록코리아", semi_capex_enabled=False)
        self.assertIsNone(res_off)
        self.assertEqual(self.bv.SEMI_CAPEX_PARSE_CALLS, before_calls)

        sec3 = self.bv.compute_section3_stock_nature_and_tp1(
            "013030", "하이록코리아", bench, df_w, df_d, sec2, 35000,
            tech_snap=tech_ok, ev_implied_g=5.0, sec8_res=sec8,
        )
        self.assertNotIn("step1_3_capex_cycle", sec3)
        self.assertNotIn("capex_decel_warn", sec3)
        self.assertEqual(self.bv.SEMI_CAPEX_PARSE_CALLS, before_calls)

        # 2) Orchestrator inheritance, diff table, and digest must have ZERO CAPEX pollution
        args = types.SimpleNamespace(corp_name="하이록코리아", code="013030")
        resolved, prov = self.ko.resolve_prep_inheritance(args, {"stock_code": "013030"}, today_str="2026-12-23")
        self.assertFalse(resolved["semi_capex_enabled"])
        self.assertNotIn("capex_cycle_phase", prov["fields"])

        diff_md = self.ko.format_ssot_comparison_table({}, {"section3": sec3, "section4": {}}, "하이록코리아")
        self.assertNotIn("Step 1.3-B", diff_md)
        self.assertNotIn("팹건설 CAPEX", diff_md)

        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "하이록코리아")
            for sf in ("2_Translated_DB", "3_Final_Reports", "Weekly_Trend"):
                os.makedirs(os.path.join(comp, sf), exist_ok=True)
            with open(os.path.join(comp, "2_Translated_DB", "valuation_metrics.json"), "w", encoding="utf-8") as f:
                json.dump({"version": "5.3", "corp_name": "하이록코리아", "section2": {}}, f, ensure_ascii=False)
            with open(os.path.join(comp, "2_Translated_DB", "auto_tables.md"), "w", encoding="utf-8") as f:
                f.write("### 📌 [코드 자동 생성 1]\n| 항목 | 값 |\n|---|---|\n| 주가 | 35,000원 |\n")
            digest_p = self.ko.build_ai_prep_digest(comp, "하이록코리아", blind=True)
            for fn in ("ai_prep_digest.md", "ai_prep_digest_compact.md", "ai_prep_digest_blind.md"):
                txt = open(os.path.join(comp, "2_Translated_DB", fn), encoding="utf-8").read()
                self.assertNotIn("반도체 팹건설 6단계 CAPEX 사이클", txt)
            self.assertTrue(os.path.exists(digest_p))
        self.assertEqual(self.bv.SEMI_CAPEX_PARSE_CALLS, before_calls)

    def test_2_semi_capex_expand_evidence_guard_overlap_cap_and_overheating_block(self):
        # 2-A) expand WITHOUT --capex-evidence -> No-Source-No-Boost blocks boost to 1.00/1.00
        s13_neutral = {"op_slope_base_mult": 1.00, "op_slope_bull_mult": 1.00, "op_slope_decel_warn": False, "ceiling_guard_triggered": False}
        r_no_ev = self.bv.compute_step1_3b_semi_capex_cycle(
            "083450", "GST", semi_capex_enabled=True, fab_stage="Stage 2",
            capex_cycle_phase="expand", capex_evidence=None,
            step1_3_res=s13_neutral, search_dirs=[],
        )
        self.assertEqual(r_no_ev["capex_source_status"], "unsourced_blocked")
        self.assertAlmostEqual(r_no_ev["capex_cycle_base_mult"], 1.00)
        self.assertAlmostEqual(r_no_ev["capex_cycle_bull_mult"], 1.00)

        # 2-B) expand WITH valid DART evidence (neutral Step 1.3) -> +4% / +6%
        ev_str = "DART 2026.3Q 분기보고서 별도 수주잔고 1,306억(+34.9% QoQ)"
        r_with_ev = self.bv.compute_step1_3b_semi_capex_cycle(
            "083450", "GST", semi_capex_enabled=True, fab_stage="Stage 2",
            capex_cycle_phase="expand", capex_evidence=ev_str,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=2.8, search_dirs=[],
        )
        self.assertEqual(r_with_ev["capex_source_status"], "cited_evidence")
        self.assertAlmostEqual(r_with_ev["capex_cycle_base_mult"], 1.04)
        self.assertAlmostEqual(r_with_ev["capex_cycle_bull_mult"], 1.06)
        self.assertAlmostEqual(r_with_ev["combined_op_capex_base_mult"], 1.04)

        # 2-C) Overlap with Step 1.3 strong_accel (1.12/1.15) -> combined strictly capped at 1.12/1.15 (zero double-count!)
        s13_strong = {"op_slope_base_mult": 1.12, "op_slope_bull_mult": 1.15, "op_slope_decel_warn": False, "ceiling_guard_triggered": False}
        r_cap = self.bv.compute_step1_3b_semi_capex_cycle(
            "083450", "GST", semi_capex_enabled=True, fab_stage="Stage 2",
            capex_cycle_phase="expand", capex_evidence=ev_str,
            step1_3_res=s13_strong, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=2.8, search_dirs=[],
        )
        self.assertTrue(r_cap["capex_overlap_absorbed"])
        self.assertLessEqual(r_cap["combined_op_capex_base_mult"], 1.12 + 1e-6)
        self.assertLessEqual(r_cap["combined_op_capex_bull_mult"], 1.15 + 1e-6)

        # 2-D) Overheating guard: 1 indicator (EV g > 15%) -> 50% cut; 2+ indicators (EV g + MFI >= 80) -> 0% blocked!
        r_hot1 = self.bv.compute_step1_3b_semi_capex_cycle(
            "083450", "GST", semi_capex_enabled=True, fab_stage="Stage 2",
            capex_cycle_phase="expand", capex_evidence=ev_str,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=22.0, curr_pbr=2.0, pbr_p90=2.8, search_dirs=[],
        )
        self.assertAlmostEqual(r_hot1["capex_cycle_base_mult"], 1.02)
        self.assertAlmostEqual(r_hot1["capex_cycle_bull_mult"], 1.03)

        r_hot2 = self.bv.compute_step1_3b_semi_capex_cycle(
            "083450", "GST", semi_capex_enabled=True, fab_stage="Stage 2",
            capex_cycle_phase="expand", capex_evidence=ev_str,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 82.0, "w_mfi14_12w_max": 85.0},
            ev_implied_g=22.0, curr_pbr=2.7, pbr_p90=2.8, search_dirs=[],
        )
        self.assertAlmostEqual(r_hot2["capex_cycle_base_mult"], 1.00)
        self.assertAlmostEqual(r_hot2["capex_cycle_bull_mult"], 1.00)

    def test_3_semi_capex_decel_and_peak_warn_discount_model_a_block_track2_keep_model_b_immutable(self):
        df_w, df_d = self._make_sample_frames(start_p=30000, end_p=41000)
        bench, sec2, sec8, tech_ok = self._base_inputs()
        # Price near Base (~38,500) with S-Curve Phase 2 so Track 2 would normally be True!
        curr_p = 39500
        s12_p2 = {"is_phase2": True, "theme_name": "HBM", "exposure_pct": 50.0, "penetration_pct": 0.0,
                  "penetration_zone": "Zone D", "bottleneck_grade": "A", "bottleneck_lead_time_months": 18,
                  "bottleneck_lead_reason": "Qual 18M", "capa_util_pct": 80.0, "curr_opm_pct": 18.0,
                  "total_sc_bn_base_mult": 1.08, "total_sc_bn_bull_mult": 1.12, "peg_factor": 0.85,
                  "scurve_sell_triggered": False}

        sec3_base = self.bv.compute_section3_stock_nature_and_tp1(
            "083450", "GST", bench, df_w, df_d, sec2, curr_p,
            scurve_override=True, step1_2_res=s12_p2, tech_snap=tech_ok, ev_implied_g=5.0, sec8_res=sec8,
            bm_slope_params={"op_slope": "accel", "slope_evidence": "high"},
        )
        s4_base = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3_base, anchor_price=curr_p)

        for ph in ("decel", "peak_warn"):
            sec3_dn = self.bv.compute_section3_stock_nature_and_tp1(
                "083450", "GST", bench, df_w, df_d, sec2, curr_p,
                scurve_override=True, step1_2_res=s12_p2, tech_snap=tech_ok, ev_implied_g=5.0, sec8_res=sec8,
                bm_slope_params={"op_slope": "accel", "slope_evidence": "high"},
                semi_capex_params={"semi_capex_enabled": True, "fab_stage": "Stage 2", "capex_cycle_phase": ph, "search_dirs": []},
            )
            s4_dn = self.bv.compute_section4_master_sop_indicators(df_d, df_w, sec2, sec3_dn, anchor_price=curr_p)

            # Model B MUST be 100% immutable (0 won diff!)
            self.assertEqual(sec3_dn["base_auto"], sec3_base["base_auto"])
            self.assertEqual(sec3_dn["bull_auto"], sec3_base["bull_auto"])
            self.assertEqual(sec3_dn["bear_auto"], sec3_base["bear_auto"])
            self.assertEqual(sec3_dn["tp1_price"], sec3_base["tp1_price"])

            # Model A MUST be discounted strictly below baseline!
            self.assertLess(sec3_dn["base_auto_a"], sec3_base["base_auto_a"])
            self.assertLess(sec3_dn["bull_auto_a"], sec3_base["bull_auto_a"])
            self.assertTrue(sec3_dn["capex_decel_warn"])

            # Track 2 breakout buying MUST be blocked!
            self.assertFalse(s4_dn["is_track2"])

        # Also check non-Track-2 (undervalued) stock: Buy1~3 & Hard Stop 1 are 100% immutable under expand/decel!
        low_p = 28000
        df_w_lo, df_d_lo = self._make_sample_frames(start_p=25000, end_p=low_p)
        sec3_lo_off = self.bv.compute_section3_stock_nature_and_tp1(
            "083450", "GST", bench, df_w_lo, df_d_lo, sec2, low_p,
            tech_snap=tech_ok, ev_implied_g=3.0, sec8_res=sec8,
        )
        s4_lo_off = self.bv.compute_section4_master_sop_indicators(df_d_lo, df_w_lo, sec2, sec3_lo_off, anchor_price=low_p)
        for ph, ev in (("expand", "DART 3Q26 수주잔고 1,306억"), ("decel", None)):
            sec3_lo_on = self.bv.compute_section3_stock_nature_and_tp1(
                "083450", "GST", bench, df_w_lo, df_d_lo, sec2, low_p,
                tech_snap=tech_ok, ev_implied_g=3.0, sec8_res=sec8,
                semi_capex_params={"semi_capex_enabled": True, "fab_stage": "Stage 2", "capex_cycle_phase": ph, "capex_evidence": ev, "search_dirs": []},
            )
            s4_lo_on = self.bv.compute_section4_master_sop_indicators(df_d_lo, df_w_lo, sec2, sec3_lo_on, anchor_price=low_p)
            self.assertEqual(sec3_lo_on["base_auto"], sec3_lo_off["base_auto"])
            self.assertEqual(s4_lo_on["buy1"], s4_lo_off["buy1"])
            self.assertEqual(s4_lo_on["buy2"], s4_lo_off["buy2"])
            self.assertEqual(s4_lo_on["buy3"], s4_lo_off["buy3"])
            self.assertEqual(s4_lo_on["init_stop_pin"], s4_lo_off["init_stop_pin"])

        # Sanity: baseline was indeed Track 2 eligible (or non-decel)
        self.assertFalse(sec3_base.get("capex_decel_warn", False))
        self.assertIsNotNone(s4_base)

    def test_4_real_html_master_report_gst_parsing_clear_switch_and_validator(self):
        import types
        html_p = next(
            (
                cand for cand in (
                    r"E:\antigravity-work\buffett\참고자료\팹건설\_archive\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                    r"E:\antigravity-work\buffett\참고자료\팹건설\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                )
                if os.path.isfile(cand)
            ),
            "",
        )
        if html_p:
            parsed = self.bv.parse_semi_capex_master_report(html_p, corp_name="GST", stock_code="083450")
            self.assertTrue(parsed["parsed"])
            self.assertTrue(parsed["matched_stock"])
            self.assertEqual(parsed["fab_stage"], "Stage 2")
            self.assertIn("Tier 1", parsed["tier_grade"] or "")
            self.assertIn("9.0개월", parsed["cycle2_peak_lead"] or "")
            self.assertIn("+47.5W", parsed["cycle2_idm_lag"] or "")
            self.assertGreaterEqual(len(parsed["mega_fab_gates"]), 4)
            self.assertIn("기각", parsed["rotation_rejection_summary"])
            self.assertGreaterEqual(len(parsed["macro_warnings"]), 4)
            # Ensure we matched GST's own row, NOT 유니셈's row that mentions "GST 대비"!
            self.assertNotIn("유니셈", parsed["tier_note"] or "")
            self.assertIn("스크러버", parsed["tier_note"] or "")

        # Test `--clear-capex-cycle` complete reversion
        old_ssot_on = {
            "stock_code": "083450",
            "input_params": {
                "code": "083450", "semi_capex_enabled": True, "fab_stage": "Stage 2",
                "capex_cycle_phase": "expand", "capex_evidence": "DART 3Q26 수주잔고 1,306억",
            },
            "step1_3_capex_cycle": {
                "semi_capex_enabled": True, "fab_stage": "Stage 2",
                "capex_cycle_phase": "expand", "capex_evidence": "DART 3Q26 수주잔고 1,306억",
            },
        }
        # Re-run WITHOUT --semi-capex on an already opted-in semi stock -> preserves opt-in!
        args_keep = types.SimpleNamespace(corp_name="GST", code="083450")
        res_keep, _ = self.ko.resolve_prep_inheritance(args_keep, old_ssot_on, today_str="2026-12-23")
        self.assertTrue(res_keep["semi_capex_enabled"])
        self.assertEqual(res_keep["capex_cycle_phase"], "expand")

        # Re-run WITH --clear-capex-cycle -> completely reverts to OFF!
        args_clr = types.SimpleNamespace(corp_name="GST", code="083450", clear_capex_cycle=True)
        res_clr, _ = self.ko.resolve_prep_inheritance(args_clr, old_ssot_on, today_str="2026-12-23")
        self.assertFalse(res_clr["semi_capex_enabled"])
        self.assertIsNone(res_clr["fab_stage"])
        self.assertIsNone(res_clr["capex_cycle_phase"])
        self.assertIsNone(res_clr["capex_evidence"])

        # Validator checks on semi_capex_enabled=True
        base_d = _load(GOLDEN[0])
        # (a) Unsourced expand boost must FAIL validate_report
        d_bad_ev = json.loads(json.dumps(base_d))
        d_bad_ev["step1_3_capex_cycle"] = {
            "semi_capex_enabled": True, "model_b_immutable": True, "fab_stage": "Stage 2",
            "capex_cycle_phase": "expand", "capex_evidence": None,
            "capex_source_status": "unsourced_blocked",
            "capex_cycle_base_mult": 1.04, "capex_cycle_bull_mult": 1.06,
            "combined_op_capex_base_mult": 1.04, "combined_op_capex_bull_mult": 1.06,
        }
        r_ev = vr.Result("bad_ev")
        vr.check_ssot(d_bad_ev, r_ev)
        self.assertTrue(any("No-Source-No-Boost" in e for e in r_ev.errors), r_ev.errors)

        # (b) decel with is_track2=True must FAIL validate_report
        d_bad_t2 = json.loads(json.dumps(base_d))
        d_bad_t2["section4"]["is_track2"] = True
        d_bad_t2["step1_3_capex_cycle"] = {
            "semi_capex_enabled": True, "model_b_immutable": True, "fab_stage": "Stage 2",
            "capex_cycle_phase": "decel", "capex_decel_warn": True,
            "capex_cycle_base_mult": 0.94, "capex_cycle_bull_mult": 0.92,
            "combined_op_capex_base_mult": 0.94, "combined_op_capex_bull_mult": 0.92,
        }
        r_t2 = vr.Result("bad_t2")
        vr.check_ssot(d_bad_t2, r_t2)
        self.assertTrue(any("is_track2 must be False" in e for e in r_t2.errors), r_t2.errors)

        # (c) Missing Stage / CAPEX in Phase 2 when semi_capex_enabled=True must FAIL check_reports
        with tempfile.TemporaryDirectory() as td:
            comp = os.path.join(td, "GST")
            for sf in ("2_Translated_DB", "3_Final_Reports", "Weekly_Trend"):
                os.makedirs(os.path.join(comp, sf), exist_ok=True)
            with open(os.path.join(comp, "3_Final_Reports", "Phase2_Story.md"), "w", encoding="utf-8") as f:
                f.write("# 📖 Phase 2 (v5.4)\n> **분석완료일**: 2026-12-23\n## 1. 일반 서사만 있음\n")
            r_rep = vr.Result("missing_stage")
            vr.check_reports(
                comp,
                {"version": "5.3", "step1_3_capex_cycle": {"semi_capex_enabled": True, "fab_stage": "Stage 2"}},
                r_rep,
            )
            self.assertTrue(any("semi_capex_enabled=True" in e for e in r_rep.errors), r_rep.errors)

    def test_5_dynamic_latest_master_report_discovery_by_version_date_and_mtime(self):
        with tempfile.TemporaryDirectory() as td:
            f_v3 = os.path.join(td, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html")
            f_v4 = os.path.join(td, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.4).html")
            with open(f_v3, "w", encoding="utf-8") as f:
                f.write("<html>v3</html>")
            with open(f_v4, "w", encoding="utf-8") as f:
                f.write("<html>v4</html>")
            # Same mtime -> ver.4 must beat ver.3
            os.utime(f_v3, (1798000000, 1798000000))
            os.utime(f_v4, (1798000000, 1798000000))
            picked1 = self.bv.discover_semi_capex_master_report(search_dirs=[td])
            self.assertEqual(os.path.basename(picked1), os.path.basename(f_v4))

            # Newer explicit date (2027.01.15) must beat older ver.4 (2026-12-23)
            f_new_date = os.path.join(td, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서_2027.01.15.html")
            with open(f_new_date, "w", encoding="utf-8") as f:
                f.write("<html>2027</html>")
            os.utime(f_new_date, (1798000000, 1798000000))
            picked2 = self.bv.discover_semi_capex_master_report(search_dirs=[td])
            self.assertEqual(os.path.basename(picked2), os.path.basename(f_new_date))

            # Even newer ver.5 with same 2027.01.15 date must beat non-versioned 2027.01.15
            f_v5 = os.path.join(td, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서_2027.01.15(ver.5).html")
            with open(f_v5, "w", encoding="utf-8") as f:
                f.write("<html>v5</html>")
            os.utime(f_v5, (1798000000, 1798000000))
            picked3 = self.bv.discover_semi_capex_master_report(search_dirs=[td])
            self.assertEqual(os.path.basename(picked3), os.path.basename(f_v5))

        # Multi-directory scan (no early return on first dir) + .html preferred over .md
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            p1_v3 = os.path.join(d1, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html")
            p2_v4_md = os.path.join(d2, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.4).md")
            p2_v4_html = os.path.join(d2, "반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.4).html")
            for p_item, body in ((p1_v3, "v3"), (p2_v4_md, "v4md"), (p2_v4_html, "v4html")):
                with open(p_item, "w", encoding="utf-8") as f:
                    f.write(body)
                os.utime(p_item, (1798000000, 1798000000))
            picked_multi = self.bv.discover_semi_capex_master_report(search_dirs=[d1, d2])
            self.assertEqual(os.path.normpath(picked_multi), os.path.normpath(p2_v4_html))

    def test_6_v542_gantt_dual_lane_parsing_and_fallbacks(self):
        html_p = next(
            (
                cand for cand in (
                    r"E:\antigravity-work\buffett\참고자료\팹건설\_archive\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                    r"E:\antigravity-work\buffett\참고자료\팹건설\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                )
                if os.path.isfile(cand)
            ),
            "",
        )
        if html_p:
            # GST (083450): 1 HI preBar (용인 Y1) + 2 physical bars (평택 P4, 청주 M15X)
            gst = self.bv.parse_semi_capex_master_report(
                html_p, corp_name="GST", stock_code="083450", today_str="2026-12-23"
            )
            self.assertTrue(gst["gantt_parsed"])
            self.assertEqual(gst["gantt_ref_date"], "2026-12-23")
            self.assertEqual(gst["pre_lane_max_cert"], "HI")
            self.assertEqual(len(gst["pre_lane_active"]), 1)
            self.assertIn("용인", gst["pre_lane_active"][0]["fab"])
            self.assertEqual(gst["pre_lane_active"][0]["cert"], "HI")
            self.assertEqual(gst["pre_lane_active"][0]["targetSt"], "S2")
            self.assertEqual(len(gst["phys_lane_active"]), 2)

            # 피에스케이홀딩스 (031980): 4 preBars (3 HI in-prog + 1 MD upcoming 90d), 4 physical bars
            pskh = self.bv.parse_semi_capex_master_report(
                html_p, corp_name="피에스케이홀딩스", stock_code="031980", today_str="2026-12-23"
            )
            self.assertTrue(pskh["gantt_parsed"])
            self.assertEqual(pskh["pre_lane_max_cert"], "HI")
            self.assertEqual(len(pskh["pre_lane_active"]), 4)
            self.assertEqual(len(pskh["phys_lane_active"]), 4)

            # 피에스케이 (319660): must NOT collide with 피에스케이홀딩스; only 평택 P5 (LO) upcoming 90d
            psk = self.bv.parse_semi_capex_master_report(
                html_p, corp_name="피에스케이", stock_code="319660", today_str="2026-12-23"
            )
            self.assertTrue(psk["gantt_parsed"])
            self.assertEqual(psk["pre_lane_max_cert"], "LO")
            self.assertEqual(len(psk["pre_lane_active"]), 1)
            self.assertIn("P5", psk["pre_lane_active"][0]["fab"])
            self.assertEqual(len(psk["phys_lane_active"]), 4)

            # 티씨케이 (064760): 3 HI upcoming 90d preBars, 0 physical bars active
            tck = self.bv.parse_semi_capex_master_report(
                html_p, corp_name="티씨케이", stock_code="064760", today_str="2026-12-23"
            )
            self.assertTrue(tck["gantt_parsed"])
            self.assertEqual(tck["pre_lane_max_cert"], "HI")
            self.assertEqual(len(tck["pre_lane_active"]), 3)
            self.assertEqual(len(tck["phys_lane_active"]), 0)

            # 원익홀딩스 (030530): excluded segment `[Tier 3 제외]` must NOT match
            wonik_h = self.bv.parse_semi_capex_master_report(
                html_p, corp_name="원익홀딩스", stock_code="030530", today_str="2026-12-23"
            )
            self.assertEqual(wonik_h["pre_lane_active"], [])
            self.assertEqual(wonik_h["pre_lane_max_cert"], "NONE")

        # Fallback checks: .md file and HTML without ganttGroups
        with tempfile.TemporaryDirectory() as td:
            md_p = os.path.join(td, "master.md")
            with open(md_p, "w", encoding="utf-8") as f:
                f.write("# Master Report\n| Stage 2 | GST (083450) | 스크러버 | x | x | x | 2.2x | 19.6% |\n")
            p_md = self.bv.parse_semi_capex_master_report(md_p, corp_name="GST", stock_code="083450")
            self.assertFalse(p_md["gantt_parsed"])
            self.assertEqual(p_md["pre_lane_active"], [])
            self.assertEqual(p_md["phys_lane_active"], [])
            self.assertEqual(p_md["pre_lane_max_cert"], "NONE")

            no_gantt_p = os.path.join(td, "no_gantt.html")
            with open(no_gantt_p, "w", encoding="utf-8") as f:
                f.write("<html><body><p>no ganttGroups here</p></body></html>")
            p_ng = self.bv.parse_semi_capex_master_report(no_gantt_p, corp_name="GST", stock_code="083450")
            self.assertFalse(p_ng["gantt_parsed"])
            self.assertEqual(p_ng["pre_lane_active"], [])
            self.assertEqual(p_ng["phys_lane_active"], [])
            self.assertEqual(p_ng["pre_lane_max_cert"], "NONE")

    def test_7_v542_pre_expand_dual_guards_overheat_cap_and_model_b_immutable(self):
        s13_neutral = {"op_slope_base_mult": 1.00, "op_slope_bull_mult": 1.00, "op_slope_decel_warn": False, "ceiling_guard_triggered": False}
        s13_strong = {"op_slope_base_mult": 1.12, "op_slope_bull_mult": 1.15, "op_slope_decel_warn": False, "ceiling_guard_triggered": False}
        ev_proxy = "DART 수시공시 단일판매 420억(2026.12.22) · 고객사 팹 클린룸 공정률 89%(HI)"

        # (a) pre_expand WITHOUT evidence -> unsourced_blocked (1.00 / 1.00)
        r_no_ev = self.bv.compute_step1_3b_semi_capex_cycle(
            "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
            capex_cycle_phase="pre_expand", capex_evidence=None,
            step1_3_res=s13_neutral, search_dirs=[], today_str="2026-12-23",
        )
        self.assertEqual(r_no_ev["capex_source_status"], "unsourced_blocked")
        self.assertAlmostEqual(r_no_ev["capex_cycle_base_mult"], 1.00)
        self.assertAlmostEqual(r_no_ev["capex_cycle_bull_mult"], 1.00)

        # (b) pre_expand WITH valid evidence (unmatched + DART disclosure) -> +2% / +3%
        r_ok = self.bv.compute_step1_3b_semi_capex_cycle(
            "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
            capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=3.0, search_dirs=[], today_str="2026-12-23",
        )
        self.assertEqual(r_ok["capex_source_status"], "cited_evidence")
        self.assertAlmostEqual(r_ok["capex_cycle_base_mult"], 1.02)
        self.assertAlmostEqual(r_ok["capex_cycle_bull_mult"], 1.03)

        # (c) pre_expand WITH valid evidence when active preBars have max_cert = MD (synthetic) -> cert_below_hi_blocked (1.00 / 1.00)
        with tempfile.TemporaryDirectory() as td:
            md_html = os.path.join(td, "capex_md.html")
            with open(md_html, "w", encoding="utf-8") as f:
                f.write("""<html><script>
const ganttGroups = [{
  id: "SEC", title: "Samsung",
  rows: [{
    fab: "테스트 Fab [계획]",
    preBars: [{ s: "2026-12-01", e: "2027-02-28", targetSt: "S4", cert: "MD", label: "MD only", targetGate: "gate", stocks: "테스트반도체" }],
    bars: []
  }]
}];
</script></html>""")
            r_md_blk = self.bv.compute_step1_3b_semi_capex_cycle(
                "999999", "테스트반도체", semi_capex_enabled=True, fab_stage="Stage 4",
                capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
                capex_report_path=md_html, step1_3_res=s13_neutral,
                tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
                ev_implied_g=5.0, curr_pbr=1.5, pbr_p90=2.8, today_str="2026-12-23",
            )
            self.assertEqual(r_md_blk["pre_lane_max_cert"], "MD")
            self.assertEqual(r_md_blk["capex_source_status"], "cert_below_hi_blocked")
            self.assertAlmostEqual(r_md_blk["capex_cycle_base_mult"], 1.00)
            self.assertAlmostEqual(r_md_blk["capex_cycle_bull_mult"], 1.00)

        # Real HTML: 피에스케이 (319660) on 2026-12-23 has only LO preBar -> cert_below_hi_blocked
        html_p = next(
            (
                cand for cand in (
                    r"E:\antigravity-work\buffett\참고자료\팹건설\_archive\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                    r"E:\antigravity-work\buffett\참고자료\팹건설\반도체_팹건설_6단계_CAPEX_순환매_마스터보고서(ver.3).html",
                )
                if os.path.isfile(cand)
            ),
            "",
        )
        if html_p:
            r_lo_blk = self.bv.compute_step1_3b_semi_capex_cycle(
                "319660", "피에스케이", semi_capex_enabled=True, fab_stage="Stage 3",
                capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
                capex_report_path=html_p, step1_3_res=s13_neutral,
                tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
                ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=3.5, today_str="2026-12-23",
            )
            self.assertEqual(r_lo_blk["pre_lane_max_cert"], "LO")
            self.assertEqual(r_lo_blk["capex_source_status"], "cert_below_hi_blocked")
            self.assertAlmostEqual(r_lo_blk["capex_cycle_base_mult"], 1.00)

            # Real HTML: 티씨케이 (064760) on 2026-12-23 has HI upcoming preBars -> allowed (+2% / +3%)
            r_hi_ok = self.bv.compute_step1_3b_semi_capex_cycle(
                "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
                capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
                capex_report_path=html_p, step1_3_res=s13_neutral,
                tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
                ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=3.5, today_str="2026-12-23",
            )
            self.assertEqual(r_hi_ok["pre_lane_max_cert"], "HI")
            self.assertEqual(r_hi_ok["capex_source_status"], "cited_evidence")
            self.assertAlmostEqual(r_hi_ok["capex_cycle_base_mult"], 1.02)
            self.assertAlmostEqual(r_hi_ok["capex_cycle_bull_mult"], 1.03)

        # (d) Overheating: 1 indicator -> 50% cut (1.01 / 1.015); 2+ indicators -> 0% blocked (1.00 / 1.00)
        r_h1 = self.bv.compute_step1_3b_semi_capex_cycle(
            "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
            capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=20.0, curr_pbr=2.0, pbr_p90=3.5, search_dirs=[], today_str="2026-12-23",
        )
        self.assertAlmostEqual(r_h1["capex_cycle_base_mult"], 1.01)
        self.assertAlmostEqual(r_h1["capex_cycle_bull_mult"], 1.015)

        r_h2 = self.bv.compute_step1_3b_semi_capex_cycle(
            "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
            capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
            step1_3_res=s13_neutral, tech_snap={"w_mfi14": 82.0, "w_mfi14_12w_max": 85.0},
            ev_implied_g=20.0, curr_pbr=3.4, pbr_p90=3.5, search_dirs=[], today_str="2026-12-23",
        )
        self.assertAlmostEqual(r_h2["capex_cycle_base_mult"], 1.00)
        self.assertAlmostEqual(r_h2["capex_cycle_bull_mult"], 1.00)

        # (e) Overlap with Step 1.3 strong_accel (1.12/1.15) -> strictly capped at 1.12 / 1.15
        r_cap = self.bv.compute_step1_3b_semi_capex_cycle(
            "064760", "티씨케이", semi_capex_enabled=True, fab_stage="Stage 5",
            capex_cycle_phase="pre_expand", capex_evidence=ev_proxy,
            step1_3_res=s13_strong, tech_snap={"w_mfi14": 55.0, "w_mfi14_12w_max": 60.0},
            ev_implied_g=5.0, curr_pbr=2.0, pbr_p90=3.5, search_dirs=[], today_str="2026-12-23",
        )
        self.assertTrue(r_cap["capex_overlap_absorbed"])
        self.assertLessEqual(r_cap["combined_op_capex_base_mult"], 1.12 + 1e-6)
        self.assertLessEqual(r_cap["combined_op_capex_bull_mult"], 1.15 + 1e-6)

        # (f) Model B & non-Track-2 SOP Buy1~3 / Hard Stop 1 MUST be 100% immutable under pre_expand
        low_p = 28000
        df_w_lo, df_d_lo = self._make_sample_frames(start_p=25000, end_p=low_p)
        bench, sec2, sec8, tech_ok = self._base_inputs()
        sec3_off = self.bv.compute_section3_stock_nature_and_tp1(
            "064760", "티씨케이", bench, df_w_lo, df_d_lo, sec2, low_p,
            tech_snap=tech_ok, ev_implied_g=3.0, sec8_res=sec8,
        )
        s4_off = self.bv.compute_section4_master_sop_indicators(df_d_lo, df_w_lo, sec2, sec3_off, anchor_price=low_p)
        sec3_pre = self.bv.compute_section3_stock_nature_and_tp1(
            "064760", "티씨케이", bench, df_w_lo, df_d_lo, sec2, low_p,
            tech_snap=tech_ok, ev_implied_g=3.0, sec8_res=sec8,
            semi_capex_params={
                "semi_capex_enabled": True, "fab_stage": "Stage 5",
                "capex_cycle_phase": "pre_expand", "capex_evidence": ev_proxy,
                "search_dirs": [], "today_str": "2026-12-23",
            },
        )
        s4_pre = self.bv.compute_section4_master_sop_indicators(df_d_lo, df_w_lo, sec2, sec3_pre, anchor_price=low_p)
        self.assertEqual(sec3_pre["base_auto"], sec3_off["base_auto"])
        self.assertEqual(sec3_pre["bull_auto"], sec3_off["bull_auto"])
        self.assertEqual(sec3_pre["bear_auto"], sec3_off["bear_auto"])
        self.assertEqual(sec3_pre["tp1_price"], sec3_off["tp1_price"])
        self.assertEqual(s4_pre["buy1"], s4_off["buy1"])
        self.assertEqual(s4_pre["buy2"], s4_off["buy2"])
        self.assertEqual(s4_pre["buy3"], s4_off["buy3"])
        self.assertEqual(s4_pre["init_stop_pin"], s4_off["init_stop_pin"])
        self.assertGreater(sec3_pre["base_auto_a"], sec3_off["base_auto_a"])

    def test_8_v542_mismatch_quadrants_stage_proxy_and_validator_guards(self):
        # 2x2 Quadrant checks
        q1 = self.bv.classify_semi_capex_mismatch_quadrant(
            "expand", True, "HI", True, sec2_res={"op_yoy_used": 25.0, "qoq_op_pct": 12.0}
        )
        self.assertEqual(q1[0], "Q1")
        q2 = self.bv.classify_semi_capex_mismatch_quadrant(
            "pre_expand", True, "HI", True, sec2_res={"op_yoy_used": 3.0, "qoq_op_pct": -2.0}
        )
        self.assertEqual(q2[0], "Q2")
        q3 = self.bv.classify_semi_capex_mismatch_quadrant(
            "peak_warn", False, "NONE", True, sec2_res={"op_yoy_used": 40.0, "qoq_op_pct": 15.0}
        )
        self.assertEqual(q3[0], "Q3")
        q3_hi_warn = self.bv.classify_semi_capex_mismatch_quadrant(
            "decel", False, "HI", True, sec2_res={"op_yoy_used": 30.0, "qoq_op_pct": 5.0}
        )
        self.assertEqual(q3_hi_warn[0], "Q3")
        q4 = self.bv.classify_semi_capex_mismatch_quadrant(
            "neutral", False, "NONE", True, sec2_res={"op_yoy_used": -10.0, "qoq_op_pct": -5.0}
        )
        self.assertEqual(q4[0], "Q4")

        # Stage proxy guides
        self.assertIn("계약부채", self.bv.get_semi_stage_proxy_guide("Stage 2"))
        self.assertIn("재공품", self.bv.get_semi_stage_proxy_guide("Stage 3"))
        self.assertIn("CoWoS", self.bv.get_semi_stage_proxy_guide("Stage 4"))
        self.assertIn("수주잔고 강요 금지", self.bv.get_semi_stage_proxy_guide("Stage 5"))

        # Validator checks for pre_expand
        base_d = _load(GOLDEN[0])
        # (a) Unsourced pre_expand boost MUST fail
        d_uns = json.loads(json.dumps(base_d))
        d_uns["step1_3_capex_cycle"] = {
            "semi_capex_enabled": True, "model_b_immutable": True, "fab_stage": "Stage 5",
            "capex_cycle_phase": "pre_expand", "capex_evidence": None,
            "capex_source_status": "unsourced_blocked",
            "pre_lane_active": [{"fab": "P4", "cert": "HI"}], "pre_lane_max_cert": "HI",
            "capex_cycle_base_mult": 1.02, "capex_cycle_bull_mult": 1.03,
            "combined_op_capex_base_mult": 1.02, "combined_op_capex_bull_mult": 1.03,
            "mismatch_quadrant": "Q2",
        }
        r_uns = vr.Result("pre_unsourced")
        vr.check_ssot(d_uns, r_uns)
        self.assertTrue(any("No-Source-No-Boost" in e for e in r_uns.errors), r_uns.errors)

        # (b) pre_expand boost with active preBars max_cert=MD or LO MUST fail
        for bad_cert in ("MD", "LO"):
            d_bc = json.loads(json.dumps(base_d))
            d_bc["step1_3_capex_cycle"] = {
                "semi_capex_enabled": True, "model_b_immutable": True, "fab_stage": "Stage 3",
                "capex_cycle_phase": "pre_expand", "capex_evidence": "DART 수시공시 단일판매 300억",
                "capex_source_status": "cited_evidence",
                "pre_lane_active": [{"fab": "P5", "cert": bad_cert}], "pre_lane_max_cert": bad_cert,
                "capex_cycle_base_mult": 1.02, "capex_cycle_bull_mult": 1.03,
                "combined_op_capex_base_mult": 1.02, "combined_op_capex_bull_mult": 1.03,
                "mismatch_quadrant": "Q4",
            }
            r_bc = vr.Result(f"pre_bad_{bad_cert}")
            vr.check_ssot(d_bc, r_bc)
            self.assertTrue(any("cert_below_hi_blocked" in e for e in r_bc.errors), r_bc.errors)


if __name__ == "__main__":
    unittest.main()
