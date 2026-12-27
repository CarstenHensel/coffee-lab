"""Origin allocations and embedded geography, without starting the notebook UI."""
import ast
import json
import re
import unittest
from pathlib import Path

import pandas as pd
from test_native_import import _load, fixture


source = Path(__file__).resolve().parents[1] / "coffee_lab.py"
tree = ast.parse(source.read_text(encoding="utf-8"))


def cell_namespace(name):
    cell = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef)
        and any(isinstance(child, ast.FunctionDef) and child.name == name for child in node.body)
    )
    # The geographic data/alias definitions are part of the cell.
    statements = [node for node in cell.body if not isinstance(node, ast.Return)]
    namespace = {"pd": pd, "re": re, "json": json}
    exec(compile(ast.Module(body=statements, type_ignores=[]), str(source), "exec"), namespace)
    return namespace


_geo = cell_namespace("origin_allocations")
_allocate = _geo["origin_allocations"]
_summary = _geo["origin_summary"]


class MapsTests(unittest.TestCase):
    def run_fixture(self, components, weight=200, ratings=(8,)):
        data = fixture()
        data["BEANS"][0]["bean_information"] = components
        data["BEANS"][0]["weight"] = weight
        brew = data["BREWS"][0]
        data["BREWS"] = [dict(brew, rating=r) for r in ratings]
        brews, bags = _load(json.dumps(data).encode(), "test.json")
        return _allocate(bags, brews)

    def test_equal_regions_share_mass_but_not_rating(self):
        a = self.run_fixture([
            {"country": "Brasil", "region": "Sul de Minas"},
            {"country": "Brazil", "region": "Mantiqueira de Minas"},
        ])
        world = _summary(a, "Country", "Purchased coffee (g)")
        brazil = _summary(a, "Brazil", "Purchased coffee (g)")
        self.assertEqual(world.location.tolist(), ["Brazil"])
        self.assertAlmostEqual(world.mass_g.iloc[0], 200)
        self.assertEqual(brazil.mass_g.tolist(), [100, 100])
        self.assertEqual(brazil.bag_equiv.tolist(), [0.5, 0.5])
        self.assertEqual(brazil.mean_rating.tolist(), [8, 8])
        self.assertTrue(brazil.mapped.all())

    def test_percentages_and_region_country_pairing(self):
        a = self.run_fixture([
            {"country": "Brazil", "region": "MG", "percentage": "60%"},
            {"country": "Colômbia", "region": "Huila", "percentage": "40"},
        ])
        world = _summary(a, "Country", "Purchased coffee (g)")
        brazil = _summary(a, "Brazil", "Purchased coffee (g)")
        self.assertEqual(world.set_index("location").mass_g.to_dict(), {"Brazil": 120, "Colombia": 80})
        self.assertEqual(brazil.location.tolist(), ["Minas Gerais"])
        self.assertEqual(brazil.uf.tolist(), ["MG"])
        self.assertAlmostEqual(brazil.mass_g.iloc[0], 120)

    def test_multiple_region_names_and_state_qualifier(self):
        a = self.run_fixture([{"country": "BR", "region": "Apuí, Amazonas / Sul de Minas"}])
        brazil = _summary(a, "Brazil", "Purchased coffee (g)")
        self.assertEqual(set(brazil.location), {"Apuí", "Sul de Minas"})
        self.assertEqual(brazil.mass_g.tolist(), [100, 100])

    def test_duplicate_origin_counts_once(self):
        a = self.run_fixture([
            {"country": "Brasil", "region": "Apui"},
            {"country": "Brazil", "region": "Apuí"},
        ], ratings=(7, 9))
        brazil = _summary(a, "Brazil", "Mean bag rating / 10")
        self.assertEqual(len(brazil), 1)
        self.assertEqual(brazil.bags.iloc[0], 1)
        self.assertEqual(brazil.rated_brews.iloc[0], 2)
        self.assertEqual(brazil.value.iloc[0], 8)
        self.assertEqual(brazil.mass_g.iloc[0], 200)

    def test_unknown_origins_are_not_redistributed(self):
        a = self.run_fixture([
            {"country": "Brazil", "region": "Unrecognized region"},
            {"percentage": 50, "farm": "An unknown origin"},
        ])
        world = _summary(a, "Country", "Purchased coffee (g)")
        brazil = _summary(a, "Brazil", "Purchased coffee (g)")
        self.assertEqual(world.mass_g.sum(), 200)
        self.assertAlmostEqual(world.loc[world.mapped, "mass_g"].sum(), 100)
        self.assertFalse(brazil.mapped.any())
        self.assertEqual(brazil.mass_g.sum(), 100)

    def test_documented_partial_share(self):
        a = self.run_fixture([{"country": "Brasil", "region": "AM", "percentage": 60}])
        world = _summary(a, "Country", "Purchased coffee (g)")
        self.assertEqual(world.set_index("location").mass_g.to_dict(), {"Brazil": 120, "Not recorded": 80})

    def test_no_rating_or_bag_weight(self):
        a = self.run_fixture([{"country": "Brazil"}], weight=0, ratings=())
        world = _summary(a, "Country", "Mean bag rating / 10")
        self.assertTrue(pd.isna(world.value.iloc[0]))
        self.assertTrue(pd.isna(world.mass_g.iloc[0]))
        self.assertEqual(world.bag_equiv.iloc[0], 1)

    def test_equal_rating_per_bag(self):
        data = fixture()
        bag = data["BEANS"][0]
        bag["bean_information"] = [{"country": "Brazil", "region": "Apuí"}]
        data["BEANS"].append(dict(bag, config={"uuid": "bag-2"}))
        brew = data["BREWS"][0]
        data["BREWS"] = [dict(brew, rating=10) for _ in range(5)]
        data["BREWS"].append(dict(brew, bean="bag-2", rating=2))
        d, b = _load(json.dumps(data).encode(), "test.json")
        a = _allocate(b, d)
        stats = _summary(a, "Brazil", "Mean bag rating / 10")
        self.assertEqual(stats.mean_rating.iloc[0], 6)
        self.assertEqual(stats.rated_bags.iloc[0], 2)

    def test_empty_inputs(self):
        data = {"BEANS": [], "BREWS": []}
        d, b = _load(json.dumps(data).encode(), "test.json")
        a = _allocate(b, d)
        self.assertTrue(_summary(a, "Country", "Purchased coffee (g)").empty)

    def test_brazil_geometry_has_27_states_and_valid_winding(self):
        # Only evaluate the boundary decoding helper, not chart code.
        decode = cell_namespace("brazil_boundaries")["brazil_boundaries"]
        features = decode()
        self.assertEqual(len(features), 27)
        self.assertEqual(set(f["properties"]["sigla"] for f in features), set(_geo["br_states"]))
        for f in features:
            geom = f["geometry"]
            polygons = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]
            for polygon in polygons:
                ring = polygon[0]
                area2 = sum(x[0]*y[1]-y[0]*x[1] for x,y in zip(ring, ring[1:]))
                self.assertLessEqual(area2, 0)
                self.assertEqual(ring[0], ring[-1])


if __name__ == "__main__":
    unittest.main()
