import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from graph import Graph  # noqa: E402
from tracer import trace  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def load_sample():
    return Graph.load(os.path.join(HERE, "sample_graph.json"))


class TraceCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = load_sample()

    def test_a_two_sanctioned_owners_via_different_companies(self):
        r = trace("a_target", self.graph)
        self.assertEqual(r["verdict"], "blocked")
        self.assertEqual(r["sanctioned_pct_low"], 55)
        self.assertEqual(r["sanctioned_pct_high"], 55)
        self.assertEqual(
            sorted(map(tuple, r["triggering_paths"])),
            [("a_s1", "a_co1", "a_target"), ("a_s2", "a_co2", "a_target")],
        )

    def test_b_five_level_chain(self):
        r = trace("b_target", self.graph)
        self.assertEqual(r["verdict"], "blocked")
        self.assertEqual(
            r["triggering_paths"],
            [["b_s", "b_c4", "b_c3", "b_c2", "b_c1", "b_target"]],
        )

    def test_b_max_depth_3_misses_chain(self):
        r = trace("b_target", self.graph, max_depth=3)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual(r["triggering_paths"], [])
        self.assertTrue(any("max_depth" in s for s in r["stopped"]))

    def test_b_max_depth_5_reaches_chain(self):
        self.assertEqual(trace("b_target", self.graph, max_depth=5)["verdict"], "blocked")
        self.assertEqual(trace("b_target", self.graph, max_depth=4)["verdict"], "unsure")

    def test_c_forty_percent_of_holding_is_not_blocked(self):
        r = trace("c_target", self.graph)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual(r["sanctioned_pct_low"], 0)
        self.assertEqual(r["sanctioned_pct_high"], 0)
        self.assertEqual(r["blocked_nodes"], ["c_s"])
        self.assertEqual(r["triggering_paths"], [])
        self.assertEqual(r["stopped"], [])

    def test_d_direct_and_indirect_stakes(self):
        r = trace("d_target", self.graph)
        self.assertEqual(r["verdict"], "blocked")
        self.assertEqual(r["sanctioned_pct_low"], 55)
        self.assertEqual(
            sorted(map(tuple, r["triggering_paths"])),
            [("d_s1", "d_target"), ("d_s2", "d_hold", "d_target")],
        )

    def test_e_band_is_unsure(self):
        r = trace("e_target", self.graph)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual(r["sanctioned_pct_low"], 25)
        self.assertEqual(r["sanctioned_pct_high"], 50)

    def test_f_cycle_terminates(self):
        r = trace("f_a", self.graph)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertTrue(any("cycle" in s for s in r["stopped"]))

    def test_g_unknown_owner_is_unsure(self):
        r = trace("g_target", self.graph)
        self.assertEqual(r["verdict"], "unsure")
        self.assertTrue(any("no owner data" in s for s in r["stopped"]))


class TraceRules(unittest.TestCase):
    def make(self, nodes, edges):
        return Graph.from_dict({"nodes": nodes, "edges": edges})

    def test_sanctioned_target_is_blocked(self):
        g = self.make(
            [{"id": "t", "name": "T", "kind": "company", "sanctioned": True}], []
        )
        r = trace("t", g)
        self.assertEqual(r["verdict"], "blocked")
        self.assertEqual(r["blocked_nodes"], ["t"])

    def test_exactly_fifty_is_blocked(self):
        g = self.make(
            [
                {"id": "t", "name": "T", "kind": "company"},
                {"id": "s", "name": "S", "kind": "person", "sanctioned": True},
                {"id": "p", "name": "P", "kind": "person"},
            ],
            [
                {"owner": "s", "owned": "t", "pct_low": 50},
                {"owner": "p", "owned": "t", "pct_low": 50},
            ],
        )
        self.assertEqual(trace("t", g)["verdict"], "blocked")

    def test_ten_percent_unknown_owner_is_not_blocked(self):
        g = self.make(
            [
                {"id": "t", "name": "T", "kind": "company"},
                {"id": "p", "name": "P", "kind": "person"},
                {"id": "u", "name": "U", "kind": "company"},
            ],
            [
                {"owner": "p", "owned": "t", "pct_low": 90},
                {"owner": "u", "owned": "t", "pct_low": 10},
            ],
        )
        r = trace("t", g)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual((r["sanctioned_pct_low"], r["sanctioned_pct_high"]), (0, 10))
        self.assertEqual(r["nodes"]["u"]["status"], "possibly_blocked")
        self.assertTrue(any("no owner data" in s for s in r["stopped"]))

    def test_45_sanctioned_plus_10_unknown_is_unsure(self):
        g = self.make(
            [
                {"id": "t", "name": "T", "kind": "company"},
                {"id": "s", "name": "S", "kind": "person", "sanctioned": True},
                {"id": "p", "name": "P", "kind": "person"},
                {"id": "u", "name": "U", "kind": "company"},
            ],
            [
                {"owner": "s", "owned": "t", "pct_low": 45},
                {"owner": "p", "owned": "t", "pct_low": 45},
                {"owner": "u", "owned": "t", "pct_low": 10},
            ],
        )
        r = trace("t", g)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual((r["sanctioned_pct_low"], r["sanctioned_pct_high"]), (45, 55))

    def test_possibly_blocked_holding_with_60_makes_target_unsure(self):
        g = self.make(
            [
                {"id": "t", "name": "T", "kind": "company"},
                {"id": "h", "name": "H", "kind": "company"},
                {"id": "u", "name": "U", "kind": "company"},
                {"id": "p", "name": "P", "kind": "person"},
                {"id": "q", "name": "Q", "kind": "person"},
            ],
            [
                {"owner": "h", "owned": "t", "pct_low": 60},
                {"owner": "p", "owned": "t", "pct_low": 40},
                {"owner": "u", "owned": "h", "pct_low": 60},
                {"owner": "q", "owned": "h", "pct_low": 40},
            ],
        )
        r = trace("t", g)
        self.assertEqual(r["nodes"]["h"]["status"], "possibly_blocked")
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual((r["sanctioned_pct_low"], r["sanctioned_pct_high"]), (0, 60))
        self.assertEqual(r["triggering_paths"], [])

    def test_unaccounted_stake_counts_toward_high_only(self):
        nodes = [
            {"id": "t", "name": "T", "kind": "company"},
            {"id": "s", "name": "S", "kind": "person", "sanctioned": True},
            {"id": "p", "name": "P", "kind": "person"},
        ]
        short = self.make(nodes, [
            {"owner": "s", "owned": "t", "pct_low": 40},
            {"owner": "p", "owned": "t", "pct_low": 20},
        ])
        r = trace("t", short)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual((r["sanctioned_pct_low"], r["sanctioned_pct_high"]), (40, 80))
        self.assertTrue(any("unaccounted" in s for s in r["stopped"]))
        small_gap = self.make(nodes, [{"owner": "p", "owned": "t", "pct_low": 90}])
        r = trace("t", small_gap)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual(r["sanctioned_pct_high"], 10)

    def test_node_statuses_in_result(self):
        r = trace("c_target", load_sample())
        self.assertEqual(r["nodes"]["c_s"], {"status": "blocked", "low": 100, "high": 100})
        self.assertEqual(r["nodes"]["c_hold"]["status"], "not_blocked")
        self.assertEqual(r["nodes"]["c_hold"]["low"], 40)
        self.assertEqual(r["nodes"]["c_p"], {"status": "not_blocked", "low": 0, "high": 0})
        r = trace("b_target", load_sample(), max_depth=3)
        self.assertEqual(r["nodes"]["b_c3"]["status"], "possibly_blocked")

    def test_steps_are_ordered_and_numbered(self):
        r = trace("a_target", load_sample())
        self.assertEqual([s["i"] for s in r["steps"]], list(range(len(r["steps"]))))
        self.assertEqual(r["steps"][0]["node"], "a_target")
        self.assertEqual(r["steps"][-1]["action"], "resolve")
        self.assertEqual(r["steps"][-1]["node"], "a_target")

    def test_unknown_company(self):
        with self.assertRaises(KeyError):
            trace("nope", load_sample())


if __name__ == "__main__":
    unittest.main()
