"""Beverage mass-balance calculations and summary regressions."""
import ast
import io
import json
import unittest
from pathlib import Path

import pandas as pd
from test_native_import import _load, fixture
from test_recipe_analytics import _tagged, _stats


def summary_functions():
    source = Path(__file__).resolve().parents[1] / "coffee_lab.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cell = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef)
        and any(isinstance(child, ast.FunctionDef) and child.name == "yield_overview" for child in node.body)
    )
    funcs = [child for child in cell.body if isinstance(child, ast.FunctionDef)]
    namespace = {"pd": pd}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), str(source), "exec"), namespace)
    return namespace["yield_overview"], namespace["yield_group_statistics"]


_overview, _group = summary_functions()


class BeverageYieldTests(unittest.TestCase):
    def native(self, records):
        data = fixture()
        base = dict(data["BREWS"][0], brew_quantity_type="GR", brew_beverage_quantity_type="GR",
                    brew_quantity=220, brew_beverage_quantity=185, grind_weight=15,
                    grind_size="42", note="AP-001")
        data["BREWS"] = []
        for i, overrides in enumerate(records):
            config = dict(base["config"], uuid=f"brew-yield-{i}",
                          unix_timestamp=base["config"]["unix_timestamp"]+60*i)
            data["BREWS"].append(dict(base, config=config, **overrides))
        return _load(json.dumps(data).encode(), "backup.json")[0]

    def test_reference_calculation(self):
        d = self.native([{}]).iloc[0]
        self.assertAlmostEqual(d.water_ratio, 220/15)
        self.assertAlmostEqual(d.beverage_ratio, 185/15)
        self.assertAlmostEqual(d.beverage_recovery_pct, 100*185/220)
        self.assertEqual(d.apparent_loss_g, 35)
        self.assertAlmostEqual(d.apparent_retention_g_per_g, 35/15)
        self.assertEqual(d.yield_status, "Usable mass pair")

    def test_zero_loss_is_valid(self):
        d = self.native([{"brew_beverage_quantity": 220}]).iloc[0]
        self.assertEqual(d.beverage_recovery_pct, 100)
        self.assertEqual(d.apparent_loss_g, 0)
        self.assertEqual(d.apparent_retention_g_per_g, 0)

    def test_no_dose_required_for_recovery_or_loss(self):
        d = self.native([{"grind_weight": 0}]).iloc[0]
        self.assertAlmostEqual(d.beverage_recovery_pct, 100*185/220)
        self.assertEqual(d.apparent_loss_g, 35)
        self.assertTrue(pd.isna(d.apparent_retention_g_per_g))

    def test_invalid_mass_and_units(self):
        d = self.native([
            {"brew_quantity": 0},
            {"brew_beverage_quantity": None},
            {"brew_quantity": -1},
            {"brew_beverage_quantity": "inf"},
            {"brew_quantity_type": "ML"},
            {"brew_beverage_quantity_type": "ML"},
            {"brew_quantity_type": None},
        ])
        self.assertTrue(d.yield_status.eq("Missing or invalid mass").all())
        self.assertTrue(d.beverage_recovery_pct.isna().all())
        self.assertTrue(d.apparent_loss_g.isna().all())
        self.assertTrue(d.apparent_retention_g_per_g.isna().all())

    def test_above_input_and_explicit_exclusion(self):
        d = self.native([
            {"brew_beverage_quantity": 250},
            {"note": "AP-001 — added milk #YIELD-EXCLUDE"},
            {"note": "AP-001 #yield-excluded"},  # not the exact opt-out tag
        ])
        self.assertEqual(d.yield_status.tolist(), [
            "Output exceeds reported water", "Excluded by comment", "Usable mass pair",
        ])
        self.assertTrue(d.beverage_recovery_pct.iloc[:2].isna().all())
        self.assertTrue(d.apparent_loss_g.iloc[:2].isna().all())
        self.assertEqual(d.beverage_g.iloc[0], 250)  # diagnostic plot retains raw mass
        self.assertEqual(d.beverage_ratio.iloc[0], 250/15)  # existing logged output ratio stays intact
        self.assertEqual(d.recipe.iloc[1], "AP-001")
        self.assertEqual(d.rating.iloc[1], 8)

    def test_summary_per_brew_average_and_coverage(self):
        d = self.native([
            {"brew_quantity": 200, "brew_beverage_quantity": 160},
            {"brew_quantity": 100, "brew_beverage_quantity": 90},
            {"brew_quantity": 100, "brew_beverage_quantity": 150, "note": "AP-002"},
            {"brew_quantity": 100, "brew_beverage_quantity": 80, "note": "AP-001 #yield-exclude"},
            {"brew_quantity": 200, "brew_beverage_quantity": 180, "grind_weight": 0},
        ])
        o = _overview(d).set_index("Metric")
        self.assertEqual(o.at["Beverage recovery (%)", "Brews"], 3)
        self.assertAlmostEqual(o.at["Beverage recovery (%)", "Mean"], (80+90+90)/3)
        self.assertEqual(o.at["Apparent retention (g/g)", "Brews"], 2)
        self.assertEqual(o.at["Beverage / coffee (g/g)", "Brews"], 2)
        g = _group(d, "recipe", "beverage_recovery_pct").set_index("recipe")
        self.assertEqual(g.index.tolist(), ["AP-001"])
        self.assertEqual(g.at["AP-001", "n"], 3)
        self.assertAlmostEqual(g.at["AP-001", "mean"], (80+90+90)/3)
        r = _stats(_tagged(d), ["recipe"]).set_index("recipe")
        self.assertEqual(r.at["AP-001", "yield_pairs"], 3)
        self.assertEqual(r.at["AP-001", "recovery"], 90)
        self.assertTrue(pd.isna(r.at["AP-002", "recovery"]))

    def test_output_ratio_can_be_known_without_water(self):
        d = self.native([{"brew_quantity_type": "ML"}])
        o = _overview(d).set_index("Metric")
        self.assertEqual(o.at["Beverage recovery (%)", "Brews"], 0)
        self.assertEqual(o.at["Beverage / coffee (g/g)", "Brews"], 1)

    def test_excel(self):
        stream = io.BytesIO()
        with pd.ExcelWriter(stream, engine="openpyxl") as workbook:
            pd.DataFrame([{
                "Bean Id": "bag-1", "Creation Date": "2026-01-03 10:00:00",
                "Rating": 8, "Ground Coffee (gr)": 15, "Amount of water": 220,
                "Beverage quantity": 185, "Notes": "AP-001",
            }]).to_excel(workbook, sheet_name="Brews", index=False)
            pd.DataFrame([{"Bean Id": "bag-1", "Name": "Example bag"}]).to_excel(
                workbook, sheet_name="Beans", index=False
            )
        d, _ = _load(stream.getvalue(), "report.xlsx")
        self.assertAlmostEqual(d.beverage_recovery_pct.iloc[0], 100*185/220)

    def test_empty_export_and_unrated_brews(self):
        empty = self.native([])
        overview = _overview(empty)
        self.assertTrue(overview["Brews"].eq(0).all())
        self.assertTrue(_group(empty, "recipe", "beverage_recovery_pct").empty)
        d = self.native([{"rating": 0}])
        self.assertEqual(_group(d, "recipe", "beverage_recovery_pct").n.iloc[0], 1)


if __name__ == "__main__":
    unittest.main()
