"""Recipe-tag extraction and experiment summaries, using synthetic records."""
import ast
import io
import json
import unittest
from pathlib import Path

import pandas as pd
from test_native_import import _load, fixture


def recipe_functions():
    source = Path(__file__).resolve().parents[1] / "coffee_lab.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cell = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef)
        and any(isinstance(child, ast.FunctionDef) and child.name == "tagged_recipes" for child in node.body)
    )
    functions = [child for child in cell.body if isinstance(child, ast.FunctionDef)]
    namespace = {"pd": pd}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), namespace)
    return namespace["tagged_recipes"], namespace["recipe_statistics"], namespace["grind_sort"]


_tagged, _stats, _sort = recipe_functions()


class RecipeTests(unittest.TestCase):
    def native(self, records):
        data = fixture()
        base = data["BREWS"][0]
        data["BREWS"] = []
        for i, overrides in enumerate(records):
            config = dict(base["config"], uuid=f"brew-{i}", unix_timestamp=base["config"]["unix_timestamp"]+60*i)
            data["BREWS"].append(dict(base, config=config, **overrides))
        return _load(json.dumps(data).encode(), "backup.json")[0]

    def test_id_anywhere_normalization_and_ambiguity(self):
        notes = [
            "AP-001 — balanced",
            "Good. Recipe: ap-01",
            "First sip\n[AP–1] (AP-001)",
            "Recipe AP-002; grind 48",
            "AP-002 compared to AP-001",
            "Only a grinder setting of 42",
            None,
            "xAP-003 does not match",
            "AP-004suffix",
            "AP-005-A",
            "AP‑1234",
            "V60-01 — legacy",
            "FP-01 — legacy",
        ]
        d = self.native([{"note": note} for note in notes])
        self.assertEqual(d["recipe"].tolist(), [
            "AP-001", "AP-001", "AP-001", "AP-002",
            "Not recorded", "Not recorded", "Not recorded", "Not recorded",
            "Not recorded", "Not recorded", "AP-1234", "Not recorded", "FP-01",
        ])
        self.assertEqual(d.recipe_status.iloc[4], "Multiple recipe IDs")
        self.assertEqual(d.recipe_status.iloc[6], "No recipe ID")
        self.assertEqual(d.recipe_status.iloc[0], "Recorded")
        self.assertEqual(d.notes.iloc[4], notes[4])

    def test_excel_note(self):
        stream = io.BytesIO()
        with pd.ExcelWriter(stream, engine="openpyxl") as workbook:
            pd.DataFrame([{
                "Bean Id": "bag-1", "Creation Date": "2026-01-03 10:00:00", "Rating": 8,
                "Notes": "Successful brew; recipe AP-012", "Grind Setting": 48,
            }]).to_excel(workbook, sheet_name="Brews", index=False)
            pd.DataFrame([{"Bean Id": "bag-1", "Name": "Example bag"}]).to_excel(
                workbook, sheet_name="Beans", index=False
            )
        d, _ = _load(stream.getvalue(), "report.xlsx")
        self.assertEqual(d.recipe.iloc[0], "AP-012")
        self.assertEqual(d.recipe_status.iloc[0], "Recorded")

    def test_group_stats_count_all_brews_but_only_average_rated(self):
        d = self.native([
            {"note": "AP-001", "grind_size": "42", "rating": 7},
            {"note": "AP-001", "grind_size": "42.0", "rating": 9},
            {"note": "AP-001", "grind_size": "48", "rating": 8},
            {"note": "AP-001", "grind_size": "42", "rating": 0},
            {"note": "AP-002", "grind_size": "42", "rating": 9},
            {"note": "AP-002", "grind_size": "48", "rating": 6},
            {"note": "AP-001 AP-002", "grind_size": "42", "rating": 10},
            {"note": "No tag", "grind_size": "42", "rating": 10},
        ])
        tagged = _tagged(d)
        self.assertEqual(len(tagged), 6)
        summary = _stats(tagged, ["recipe"]).set_index("recipe")
        self.assertEqual(summary.at["AP-001", "brews"], 4)
        self.assertEqual(summary.at["AP-001", "rated"], 3)
        self.assertEqual(summary.at["AP-001", "mean"], 8)
        self.assertEqual(summary.at["AP-001", "bags"], 1)
        by_setting = _stats(tagged, ["recipe", "setting"]).set_index(["recipe", "setting"])
        self.assertEqual(by_setting.at[("AP-001", "42"), "mean"], 8)
        self.assertEqual(by_setting.at[("AP-001", "42"), "rated"], 2)
        self.assertAlmostEqual(by_setting.at[("AP-001", "42"), "sd"], 2**0.5)
        self.assertEqual(by_setting.at[("AP-002", "48"), "mean"], 6)
        self.assertTrue(pd.isna(by_setting.at[("AP-002", "48"), "sd"]))

    def test_missing_and_nonnumeric_grind_notation(self):
        d = self.native([
            {"note": "AP-001", "grind_size": "12 + 1", "rating": 7},
            {"note": "AP-001", "grind_size": None, "rating": 8},
            {"note": "AP-001", "grind_size": "0", "rating": 9},
        ])
        t = _tagged(d)
        self.assertEqual(t.setting.tolist(), ["12 + 1", "Not recorded", "0"])
        self.assertEqual(sorted(["8", "48", "10", "12 + 1"], key=_sort), ["8", "10", "48", "12 + 1"])

    def test_empty_and_unrated(self):
        d = self.native([{"note": "AP-001", "rating": 0}, {"note": "no tag"}])
        t = _tagged(d)
        stats = _stats(t, ["recipe"])
        self.assertEqual(stats.brews.iloc[0], 1)
        self.assertEqual(stats.rated.iloc[0], 0)
        self.assertTrue(pd.isna(stats["mean"].iloc[0]))
        self.assertTrue(_stats(_tagged(d.iloc[0:0]), ["recipe", "bean"]).empty)
        self.assertTrue(_tagged(self.native([])).empty)

    def test_different_grinders_and_beans_remain_separate(self):
        data = fixture()
        base = data["BREWS"][0]
        second = dict(data["BEANS"][0], config={"uuid": "bag-2"}, name="Second coffee")
        data["BEANS"].append(second)
        data["MILL"].append({"config": {"uuid": "mill-2"}, "name": "Second grinder"})
        data["BREWS"] = [
            dict(base, note="AP-001", grind_size=42, rating=9),
            dict(base, note="AP-001", grind_size=42, mill="mill-2", rating=5),
            dict(base, note="AP-001", grind_size=42, bean="bag-2", rating=7),
        ]
        d, _ = _load(json.dumps(data).encode(), "backup.json")
        stats = _stats(_tagged(d), ["recipe", "bean", "grinder", "method", "setting"])
        self.assertEqual(len(stats), 3)
        self.assertEqual(set(stats["mean"]), {5, 7, 9})


if __name__ == "__main__":
    unittest.main()
