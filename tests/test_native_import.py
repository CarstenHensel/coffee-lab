"""Regression tests for the notebook importer, using synthetic data only."""
import ast
import io
import json
import re
import unittest
import zipfile
from pathlib import Path

import pandas as pd


def import_functions():
    """Evaluate only the notebook's importer cell, without starting the UI."""
    source = Path(__file__).resolve().parents[1] / "coffee_lab.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    cell = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and any(isinstance(child, ast.FunctionDef) and child.name == "load_export" for child in node.body)
    )
    functions = [child for child in cell.body if isinstance(child, ast.FunctionDef)]
    namespace = {"io": io, "json": json, "pd": pd, "re": re, "zipfile": zipfile}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), namespace)
    return namespace["load_export"], namespace["taste_statistics"]


def fixture():
    return {
        "BEANS": [{
            "config": {"uuid": "bag-1"},
            "name": "Example bag", "roaster": "Example",
            "roastingDate": "2026-01-01", "openDate": "2026-01-03T00:30:00Z",
            "buyDate": "2026-01-02", "unfrozenDate": "2026-01-02",
            "weight": 200, "cost": 40, "co2e_kg": 8, "finished": True,
            "bean_information": [{"country": "Brazil", "processing": "washed"},
                                 {"country": "Colombia", "processing": "washed"}],
        }],
        "BREWS": [{
            "config": {"uuid": "brew-1", "unix_timestamp": int(pd.Timestamp("2026-01-03T13:00:00Z").timestamp())},
            "bean": "bag-1", "mill": "mill-1", "method_of_preparation": "method-1",
            "grind_size": "12 + 1", "grind_weight": 15,
            "brew_quantity": 220, "brew_quantity_type": "ML",
            "brew_beverage_quantity": 190, "brew_beverage_quantity_type": "GR",
            "brew_time": 120, "brew_time_milliseconds": 250, "rating": 8,
        }],
        "MILL": [{"config": {"uuid": "mill-1"}, "name": "Example mill"}],
        "PREPARATION": [{"config": {"uuid": "method-1"}, "name": "Example preparation"}],
        "SETTINGS": [{"cloud_ai_api_key": "placeholder-secret-not-for-analysis"}],
    }


_load, _taste_statistics = import_functions()


class ImportTests(unittest.TestCase):
    load = staticmethod(_load)
    taste_statistics = staticmethod(_taste_statistics)

    def test_native_zip_json(self):
        data = json.dumps(fixture()).encode()
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("Beanconqueror.json", data)
        zipped, bags_zip = self.load(stream.getvalue(), "backup.zip")
        raw, bags_raw = self.load(data, "backup.json")
        pd.testing.assert_frame_equal(zipped, raw)
        pd.testing.assert_frame_equal(bags_zip, bags_raw)
        self.assertEqual(len(raw), 1)
        self.assertEqual(raw.days_open.iloc[0], 1)
        self.assertEqual(raw.days_since_purchase.iloc[0], 1)
        self.assertEqual(raw.bean_age_days.iloc[0], 2)
        self.assertEqual(raw.open_date.iloc[0].date().isoformat(), "2026-01-02")
        self.assertTrue(raw.archived.iloc[0])
        self.assertEqual(raw.country.iloc[0], "Brazil / Colombia")
        self.assertEqual(raw.processing.iloc[0], "washed")
        self.assertEqual(raw.brew_time_s.iloc[0], 120.25)
        self.assertTrue(pd.isna(raw.water_g.iloc[0]))  # mL is not mass.
        self.assertTrue(pd.isna(raw.grind_setting.iloc[0]))
        self.assertEqual(raw.co2e_per_brew_g.iloc[0], 120)
        self.assertNotIn("placeholder-secret", raw.to_json())
        self.assertNotIn("placeholder-secret", bags_raw.to_json())
        utc, _ = self.load(data, "backup.json", timezone="UTC")
        self.assertEqual(utc.days_open.iloc[0], 0)

    def test_excel_without_open_date(self):
        stream = io.BytesIO()
        with pd.ExcelWriter(stream, engine="openpyxl") as workbook:
            pd.DataFrame([{
                "Bean Id": "bag-1", "Creation Date": "2026-01-03 10:00:00",
                "Rating": 8, "Ground Coffee (gr)": 15, "Amount of water": 225,
                "Brew Temperature": 0, "Grind Setting": 20,
            }]).to_excel(workbook, sheet_name="Brews", index=False)
            pd.DataFrame([{
                "Bean Id": "bag-1", "Name": "Example bag",
                "Roast date": "2026-01-01", "Weight": 200, "Cost": 40,
            }]).to_excel(workbook, sheet_name="Beans", index=False)
        d, _ = self.load(stream.getvalue(), "report.xlsx")
        self.assertTrue(d.days_open.isna().all())
        self.assertTrue(d.temperature_c.isna().all())
        self.assertEqual(d.water_ratio.iloc[0], 15)
        self.assertEqual(d.bean_age_days.iloc[0], 2)
        self.assertEqual(d.cost_per_brew.iloc[0], 3)

    def test_detailed_single_origin_and_elevation_range(self):
        f = fixture()
        bag = f["BEANS"][0]
        bag["beanMix"] = "SINGLE_ORIGIN"
        bag["bean_information"] = [{
            "country": "Brazil", "region": "Example region",
            "farm": "Example farm", "farmer": "Example producer",
            "variety": "Bourbon", "processing": "natural",
            "elevation": "1,200–1,400 m", "certification": "Organic",
        }]
        d, b = self.load(json.dumps(f).encode(), "detailed.json")
        self.assertEqual(d.elevation_m.iloc[0], 1300)
        self.assertEqual(d.elevation_raw.iloc[0], "1,200–1,400 m")
        self.assertEqual(d.certification_status.iloc[0], "Yes")
        self.assertEqual(d.certification_raw.iloc[0], "Organic")
        self.assertEqual(b.farm.iloc[0], "Example farm")
        self.assertEqual(b.farmer.iloc[0], "Example producer")
        self.assertEqual(b.variety.iloc[0], "Bourbon")
        self.assertEqual(d.region.iloc[0], "Example region")

    def test_certification_unknown_is_not_no_and_blend_is_not_mean(self):
        f = fixture()
        bag = f["BEANS"][0]
        bag["beanMix"] = "BLEND"
        bag["bean_information"] = [
            {"country": "Brazil", "elevation": "1200 m", "certification": "Yes"},
            {"country": "Colombia", "elevation": "1700 m", "certification": "No"},
        ]
        d, _ = self.load(json.dumps(f).encode(), "blend.json")
        self.assertTrue(d.elevation_m.isna().all())
        self.assertEqual(d.certification_status.iloc[0], "Mixed")
        self.assertEqual(d.elevation_raw.iloc[0], "1200 m / 1700 m")
        bag["bean_information"][1].pop("certification")
        d, _ = self.load(json.dumps(f).encode(), "partial.json")
        self.assertEqual(d.certification_status.iloc[0], "Partial / unknown")
        bag["bean_information"] = [{"country": "Brazil", "certification": "Organic"}]
        d, _ = self.load(json.dumps(f).encode(), "incomplete_blend.json")
        self.assertEqual(d.certification_status.iloc[0], "Partial / unknown")
        bag["beanMix"] = "SINGLE_ORIGIN"
        for raw in ["", "Unknown", None, "N/A"]:
            bag["bean_information"] = [{"country": "Brazil", "certification": raw}]
            d, _ = self.load(json.dumps(f).encode(), "unknown.json")
            self.assertTrue(d.certification_status.isna().all(), raw)
        for raw in ["No", "none", False, "Não"]:
            bag["bean_information"] = [{"country": "Brazil", "certification": raw}]
            d, _ = self.load(json.dumps(f).encode(), "no.json")
            self.assertEqual(d.certification_status.iloc[0], "No", raw)

    def test_blend_with_one_reported_elevation(self):
        f = fixture()
        bag = f["BEANS"][0]
        bag["beanMix"] = "BLEND"
        bag["bean_information"] = [{"country": "Brazil", "elevation": "1250"}]
        d, b = self.load(json.dumps(f).encode(), "blend.json")
        self.assertEqual(d.elevation_m.iloc[0], 1250)
        self.assertEqual(b.elevation_m.iloc[0], 1250)
        self.assertEqual(d.elevation_basis.iloc[0], "Blend: single reported value")

    def test_multiple_origin_elevation_coverage(self):
        f = fixture()
        bag = f["BEANS"][0]
        bag["beanMix"] = "BLEND"
        bag["bean_information"] = [
            {"country": "Brazil", "elevation": "1250"},
            {"country": "Colombia"},
        ]
        d, _ = self.load(json.dumps(f).encode(), "partial.json")
        self.assertEqual(d.elevation_m.iloc[0], 1250)
        self.assertEqual(d.elevation_basis.iloc[0], "Partial origin coverage")
        bag["bean_information"][1]["elevation"] = "1,250 m"
        d, _ = self.load(json.dumps(f).encode(), "shared.json")
        self.assertEqual(d.elevation_m.iloc[0], 1250)
        self.assertEqual(d.elevation_basis.iloc[0], "Same plotted value across origins")
        bag["bean_information"][1]["elevation"] = "1500"
        d, _ = self.load(json.dumps(f).encode(), "different.json")
        self.assertTrue(d.elevation_m.isna().all())
        self.assertEqual(d.elevation_basis.iloc[0], "Different origin elevations")
        bag["bean_information"][1]["elevation"] = "5000 ft"
        d, _ = self.load(json.dumps(f).encode(), "ambiguous.json")
        self.assertTrue(d.elevation_m.isna().all())
        self.assertEqual(d.elevation_basis.iloc[0], "Unparseable or ambiguous")

    def test_elevation_formats(self):
        f = fixture()
        bag = f["BEANS"][0]
        bag["beanMix"] = "SINGLE_ORIGIN"
        for raw, expected in [
            ("1.200–1.400 m", 1300), ("1 250 m", 1250),
            ("1400 masl", 1400), (1300, 1300),
            ("4000 ft", None), ("1200+", None), ("1400-1000", None),
            ("lowland", None),
        ]:
            bag["bean_information"] = [{"elevation": raw}]
            d, _ = self.load(json.dumps(f).encode(), "elevation.json")
            if expected is None:
                self.assertTrue(d.elevation_m.isna().all(), raw)
            else:
                self.assertEqual(d.elevation_m.iloc[0], expected, raw)

    def test_excel_detailed_bean_fields(self):
        stream = io.BytesIO()
        with pd.ExcelWriter(stream, engine="openpyxl") as workbook:
            pd.DataFrame([{
                "Bean Id": "bag-1", "Creation Date": "2026-01-03 10:00:00",
                "Rating": 8,
            }]).to_excel(workbook, sheet_name="Brews", index=False)
            pd.DataFrame([{
                "Bean Id": "bag-1", "Name": "Example bag", "Blend": "Single Origin",
                "1. Country": "Brazil", "1. Region": "Example region",
                "1. Farm": "Example farm", "1. Elevation": "1200-1400",
                "1. Bean certification": "No",
                "2. Country": None, "2. Elevation": None, "2. Bean certification": "",
            }]).to_excel(workbook, sheet_name="Beans", index=False)
        d, b = self.load(stream.getvalue(), "details.xlsx")
        self.assertEqual(d.elevation_m.iloc[0], 1300)
        self.assertEqual(d.certification_status.iloc[0], "No")
        self.assertEqual(d.region.iloc[0], "Example region")
        self.assertEqual(b.farm.iloc[0], "Example farm")

    def test_bag_weighting_avoids_frequent_bag_bias(self):
        data = pd.DataFrame({
            "country": ["Brazil", "Brazil", "Brazil", "Brazil", "Not recorded", pd.NA],
            "bean_id": ["bag-1", "bag-1", "bag-1", "bag-2", "bag-3", "bag-4"],
            "rating": [8, 8, 8, 4, 9, 10],
        })
        by_bag = self.taste_statistics(data, "country", "Equal weight per bag")
        by_brew = self.taste_statistics(data, "country", "Every rated brew")
        self.assertEqual(by_bag["mean"].iloc[0], 6)
        self.assertEqual(by_brew["mean"].iloc[0], 7)
        self.assertEqual(by_bag["n"].iloc[0], 4)
        self.assertEqual(by_bag["bags"].iloc[0], 2)
        self.assertEqual(len(by_bag), 1)

    def test_empty_export(self):
        d, b = self.load(b'{"BEANS":[],"BREWS":[]}', "empty.json")
        self.assertTrue(d.empty)
        self.assertTrue(b.empty)

    def test_malformed_export(self):
        with self.assertRaises(ValueError):
            self.load(b'{"not_a_backup":[]}', "invalid.json")

    def test_zip_without_database(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("unrelated.json", "{}")
        with self.assertRaises(ValueError):
            self.load(stream.getvalue(), "backup.zip")


if __name__ == "__main__":
    unittest.main()
