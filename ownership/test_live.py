import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import companies_house as ch  # noqa: E402
import sanctions  # noqa: E402
from tracer import trace  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))

with open(os.path.join(HERE, "fixtures", "companies_house_recorded.json"), encoding="utf-8") as f:
    RECORDED = json.load(f)

# Synthetic SDN rows in the real sdn.csv column layout. Names are fictional.
SDN_ROWS = [
    ["9001", "RASTEL, Viktor", "individual", "RUSSIA-EO14024", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-",
     "DOB 01 Jan 1970; a.k.a. 'RASTELL, Victor'."],
    ["9002", "BOREALIS TRADING CO., LTD.", "-0- ", "SDGT", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-"],
]


def sdn_list():
    return sanctions.SdnList(SDN_ROWS, 0)


def fixture_client(responses, tmp):
    calls = []

    def fetch(path):
        calls.append(path)
        r = responses.get(path)
        return (r["status"], r["data"]) if r else (404, None)

    client = ch.Client(fetch, cache_dir=tmp)
    client.calls = calls
    return client


def company(number, name):
    return {f"/company/{number}": {"status": 200, "data": {"company_name": name, "company_number": number}}}


def psc(number, *items):
    return {f"/company/{number}/persons-with-significant-control":
            {"status": 200, "data": {"items": list(items)}}}


def individual(name, nature, **extra):
    return {"kind": "individual-person-with-significant-control", "name": name,
            "natures_of_control": [nature], "date_of_birth": {"month": 3, "year": 1970}, **extra}


def corporate(name, number, nature, authority="England"):
    return {"kind": "corporate-entity-person-with-significant-control", "name": name,
            "natures_of_control": [nature],
            "identification": {"registration_number": number, "legal_authority": authority,
                               "place_registered": authority, "country_registered": authority}}


class Listed(unittest.TestCase):
    def test_is_listed(self):
        key = "psc_exempt_as_trading_on_uk_regulated_market"
        self.assertTrue(ch.is_listed({"exemptions": {key: {"items": [{"exempt_from": "2018-06-18"}]}}}))
        self.assertFalse(ch.is_listed({"exemptions": {key: {"items": [
            {"exempt_from": "2018-06-18", "exempt_to": "2020-01-01"}]}}}))
        self.assertFalse(ch.is_listed({"exemptions": {"psc_exempt_as_shares_admitted_on_market": {"items": [
            {"exempt_from": "2018-06-18"}]}}}))
        self.assertFalse(ch.is_listed({"exemptions": {"disclosure_transparency_rules_chapter_five_applies": {
            "items": [{"exempt_from": "2018-06-18"}]}}}))
        self.assertFalse(ch.is_listed(None))

    def test_no_exemption_stays_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            resp = {**company("00000001", "PRIVATE LTD"), **psc("00000001")}
            g, root, _ = ch.build_graph("00000001", fixture_client(resp, tmp), sdn_list())
            r = trace(root, g)
            self.assertEqual(r["verdict"], "unsure")
            self.assertEqual(r["nodes"][root]["status"], "possibly_blocked")

    def test_listed_company_that_is_sanctioned_is_still_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            resp = {**company("00000001", "Borealis Trading Company Limited"), **psc("00000001"),
                    "/company/00000001/exemptions": {"status": 200, "data": {"exemptions": {
                        "psc_exempt_as_trading_on_uk_regulated_market": {"items": [{"exempt_from": "2018-01-01"}]}}}}}
            g, root, _ = ch.build_graph("00000001", fixture_client(resp, tmp), sdn_list())
            self.assertEqual(trace(root, g)["verdict"], "blocked")

    def test_listed_with_sanctions_list_unavailable_is_not_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            g, root, _ = ch.build_graph("00519500", fixture_client(RECORDED, tmp), None)
            self.assertEqual(trace(root, g)["verdict"], "unsure")


class Bands(unittest.TestCase):
    def test_share_bands(self):
        self.assertEqual(ch.share_band(["ownership-of-shares-25-to-50-percent"]), (25, 50))
        self.assertEqual(ch.share_band(["ownership-of-shares-50-to-75-percent"]), (50, 75))
        self.assertEqual(ch.share_band(["ownership-of-shares-75-to-100-percent"]), (75, 100))
        self.assertEqual(ch.share_band(["ownership-of-shares-25-to-50-percent-as-trust"]), (25, 50))
        self.assertIsNone(ch.share_band(["voting-rights-75-to-100-percent"]))
        self.assertIsNone(ch.share_band(["significant-influence-or-control"]))

    def test_uk_vs_foreign_corporate(self):
        self.assertTrue(ch.is_uk_corporate({"registration_number": "123", "country_registered": "England"}))
        self.assertTrue(ch.is_uk_corporate({"registration_number": "SC1", "legal_authority": "Companies Act 2006"
                                            , "place_registered": "Scotland"}))
        self.assertFalse(ch.is_uk_corporate({"registration_number": "123", "country_registered": "Delaware"}))
        self.assertFalse(ch.is_uk_corporate({"country_registered": "England"}))
        self.assertFalse(ch.is_uk_corporate(None))


class RecordedFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = fixture_client(RECORDED, self.tmp.name)

    def test_tesco_stores_chain_to_listed_parent(self):
        g, root, _ = ch.build_graph("00519500", self.client, sdn_list())
        self.assertEqual(root, "ch:00519500")
        names = [g.nodes[i].name for i in ("ch:00519500", "ch:00243011", "ch:00445790")]
        self.assertEqual(names, ["TESCO STORES LIMITED", "TESCO HOLDINGS LIMITED", "TESCO PLC"])
        self.assertEqual([(e.pct_low, e.pct_high) for e in g.edges], [(75, 100), (75, 100)])
        r = trace(root, g)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual(r["stopped"], [])
        self.assertEqual(r["nodes"]["ch:00445790"]["status"], "listed_company")
        self.assertEqual(r["nodes"]["ch:00243011"]["status"], "not_blocked")
        self.assertEqual(r["notes"], ["TESCO PLC: " + ch.LISTED_NOTE])

    def test_sainsburys_chain_to_listed_parent(self):
        g, root, _ = ch.build_graph("03261722", self.client, sdn_list())
        r = trace(root, g)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual(r["nodes"]["ch:00185647"]["status"], "listed_company")

    def test_listed_company_without_psc(self):
        g, root, _ = ch.build_graph("445790", self.client, sdn_list())
        self.assertEqual(root, "ch:00445790")
        self.assertEqual(g.edges, [])
        r = trace(root, g)
        self.assertEqual(r["verdict"], "not_blocked")
        self.assertEqual(r["nodes"][root]["status"], "listed_company")

    def test_foreign_parent_is_outside_uk_registry(self):
        g, root, _ = ch.build_graph("03977902", self.client, sdn_list())
        foreign = [n for n in g.nodes.values() if n.stop_reason == "outside UK registry"]
        self.assertEqual([n.name for n in foreign], ["Alphabet, Inc."])
        r = trace(root, g)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual(r["nodes"][foreign[0].id]["status"], "possibly_blocked")
        self.assertTrue(any("outside UK registry" in s for s in r["stopped"]))
        self.assertNotIn("ch:", foreign[0].id)

    def test_responses_are_cached(self):
        ch.build_graph("00519500", self.client, sdn_list())
        n = len(self.client.calls)
        ch.build_graph("00519500", self.client, sdn_list())
        self.assertEqual(len(self.client.calls), n)

    def test_unknown_company(self):
        g, root, _ = ch.build_graph("99999999", self.client, sdn_list())
        self.assertEqual(g.nodes[root].stop_reason, "not found in UK registry")


class SyntheticRegister(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_trace(self, responses, number="00000001", sdn="default", **kw):
        client = fixture_client(responses, tempfile.mkdtemp(dir=self.tmp.name))
        sdn = sdn_list() if sdn == "default" else sdn
        g, root, meta = ch.build_graph(number, client, sdn, **kw)
        return g, trace(root, g, kw.get("max_depth", 10)), meta

    def test_sanctioned_individual_with_75_to_100_blocks(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", individual("Mr Viktor Rastel", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp)
        self.assertEqual(r["verdict"], "blocked")
        owner = [n for n in g.nodes.values() if n.kind == "person"][0]
        self.assertTrue(owner.sanctioned)
        self.assertEqual(owner.sdn_match["uid"], "9001")
        self.assertGreaterEqual(owner.sdn_match["score"], sanctions.THRESHOLD)

    def test_blocked_passes_through_uk_corporate_owner(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", corporate("MIDCO LTD", "00000002", "ownership-of-shares-50-to-75-percent")),
                **company("00000002", "MIDCO LTD"),
                **psc("00000002", individual("Viktor Rastel", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp)
        self.assertEqual(r["verdict"], "blocked")
        self.assertEqual(r["sanctioned_pct_low"], 50)
        self.assertEqual(len(r["triggering_paths"]), 1)
        self.assertEqual(len(r["triggering_paths"][0]), 3)

    def test_sanctioned_entity_matched_by_name(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", corporate("Borealis Trading Company Limited", "00000002",
                                            "ownership-of-shares-75-to-100-percent"))}
        resp.update(company("00000002", "Borealis Trading Company Limited"))
        g, r, _ = self.run_trace(resp)
        self.assertEqual(g.nodes["ch:00000002"].sdn_match["uid"], "9002")
        self.assertEqual(r["verdict"], "blocked")

    def test_clean_person_is_not_blocked_and_unlisted_remainder_counts(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", individual("Mr John Smith", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp)
        self.assertEqual(r["verdict"], "not_blocked")
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", individual("Mr John Smith", "ownership-of-shares-25-to-50-percent"))}
        g, r, _ = self.run_trace(resp)
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual((r["sanctioned_pct_low"], r["sanctioned_pct_high"]), (0, 50))

    def test_different_birth_year_is_not_a_match(self):
        item = individual("Mr Viktor Rastel", "ownership-of-shares-75-to-100-percent")
        item["date_of_birth"] = {"month": 5, "year": 1988}
        resp = {**company("00000001", "ACME LTD"), **psc("00000001", item)}
        g, r, _ = self.run_trace(resp)
        owner = [n for n in g.nodes.values() if n.kind == "person"][0]
        self.assertFalse(owner.sanctioned)
        self.assertFalse(owner.possible_match)
        self.assertIsNone(owner.sdn_match)
        self.assertEqual(r["verdict"], "not_blocked")

    def test_missing_registry_birth_year_is_possible_match_not_sanctioned(self):
        item = individual("Mr Viktor Rastel", "ownership-of-shares-75-to-100-percent")
        del item["date_of_birth"]
        resp = {**company("00000001", "ACME LTD"), **psc("00000001", item)}
        g, r, _ = self.run_trace(resp)
        owner = [n for n in g.nodes.values() if n.kind == "person"][0]
        self.assertFalse(owner.sanctioned)
        self.assertTrue(owner.possible_match)
        self.assertEqual(owner.sdn_match["dob"], "not_confirmed")
        self.assertEqual(r["verdict"], "unsure")
        self.assertEqual(r["nodes"][owner.id]["status"], "possibly_blocked")
        self.assertTrue(any("possible name match, DOB not confirmed" in s for s in r["stopped"]))
        self.assertEqual(r["blocked_nodes"], [])

    def test_sdn_entry_without_dob_is_possible_match(self):
        rows = [["9003", "TARN, Mikhail", "individual", "X", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-", "-0-"]]
        hit = sanctions.SdnList(rows, 0).match("Mr Mikhail Tarn", "person", birth_year=1970)
        self.assertEqual(hit["dob"], "not_confirmed")

    def test_ceased_and_control_only_pscs_are_not_counted(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001",
                      individual("Mr Viktor Rastel", "ownership-of-shares-75-to-100-percent", ceased_on="2020-01-01"),
                      individual("Mr John Smith", "voting-rights-75-to-100-percent"))}
        g, r, meta = self.run_trace(resp)
        self.assertEqual(g.edges, [])
        self.assertTrue(meta["notes"])
        self.assertEqual(r["verdict"], "unsure")

    def test_super_secure_psc_is_not_checked(self):
        item = {"kind": "super-secure-person-with-significant-control", "name": "x", "etag": "e1",
                "natures_of_control": ["ownership-of-shares-75-to-100-percent"]}
        resp = {**company("00000001", "ACME LTD"), **psc("00000001", item)}
        g, r, _ = self.run_trace(resp)
        self.assertEqual(r["verdict"], "unsure")
        self.assertTrue(any("sanctions not checked" in s for s in r["stopped"]))

    def test_sanctions_list_unavailable_is_never_clean(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", individual("Mr John Smith", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp, sdn=None)
        self.assertTrue(all(n.unchecked for n in g.nodes.values()))
        self.assertEqual(r["verdict"], "unsure")
        self.assertNotEqual(r["verdict"], "not_blocked")
        self.assertTrue(any("sanctions not checked" in s for s in r["stopped"]))

    def test_max_depth_stops_crawl(self):
        resp = {**company("00000001", "ACME LTD"),
                **psc("00000001", corporate("MIDCO LTD", "00000002", "ownership-of-shares-75-to-100-percent")),
                **company("00000002", "MIDCO LTD"),
                **psc("00000002", individual("Viktor Rastel", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp, max_depth=1)
        self.assertEqual(r["verdict"], "unsure")
        self.assertTrue(any("max_depth" in s for s in r["stopped"]))

    def test_cycle_between_companies_terminates(self):
        resp = {**company("00000001", "A LTD"), **company("00000002", "B LTD"),
                **psc("00000001", corporate("B LTD", "00000002", "ownership-of-shares-75-to-100-percent")),
                **psc("00000002", corporate("A LTD", "00000001", "ownership-of-shares-75-to-100-percent"))}
        g, r, _ = self.run_trace(resp)
        self.assertIn(r["verdict"], ("unsure", "not_blocked"))
        self.assertTrue(any("cycle" in s for s in r["stopped"]))


class SdnMatching(unittest.TestCase):
    def test_person_match_and_alias(self):
        s = sdn_list()
        self.assertEqual(s.match("Mr Viktor RASTEL", "person")["uid"], "9001")
        self.assertEqual(s.match("Victor Rastell", "person")["uid"], "9001")
        self.assertIsNone(s.match("Mrs Jane Smith", "person"))
        self.assertIsNone(s.match("Viktor Smith", "person"))

    def test_birth_year_rules(self):
        s = sdn_list()
        self.assertEqual(s.match("Viktor Rastel", "person", birth_year=1970)["dob"], "confirmed")
        self.assertIsNone(s.match("Viktor Rastel", "person", birth_year=1971))
        self.assertEqual(s.match("Viktor Rastel", "person")["dob"], "not_confirmed")

    def test_dob_year_parsing(self):
        self.assertEqual(sanctions.dob_years("DOB 10 Dec 1948; POB x"), frozenset({1948}))
        self.assertEqual(sanctions.dob_years("DOB 1960 to 1962; alt. DOB 1970"), frozenset({1960, 1961, 1962, 1970}))
        self.assertEqual(sanctions.dob_years("DOB circa 1960"), frozenset(range(1958, 1963)))
        self.assertEqual(sanctions.dob_years("nationality X"), frozenset())

    def test_person_does_not_match_entity_list(self):
        self.assertIsNone(sdn_list().match("Borealis Trading", "person"))
        self.assertEqual(sdn_list().match("BOREALIS TRADING LIMITED", "company")["uid"], "9002")

    def test_load_download_cache_and_failure(self):
        row = ('9001,"RASTEL, Viktor",individual,RUSSIA-EO14024,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- \r\n').encode()
        with tempfile.TemporaryDirectory() as tmp:
            calls = []

            def ok():
                calls.append(1)
                return row

            lst, err = sanctions.load(tmp, download=ok)
            self.assertIsNone(err)
            self.assertEqual(lst.count, 1)
            sanctions.load(tmp, download=ok)
            self.assertEqual(len(calls), 1)

            def boom():
                raise OSError("offline")

            lst, err = sanctions.load(tmp, download=boom, max_age=-1)
            self.assertIsNotNone(lst)
            self.assertIn("older cached copy", err)

        with tempfile.TemporaryDirectory() as tmp:
            lst, err = sanctions.load(tmp, download=boom)
            self.assertIsNone(lst)
            self.assertIn("download failed", err)


class LiveEndpoint(unittest.TestCase):
    def test_live_trace_payload(self):
        import server
        with tempfile.TemporaryDirectory() as tmp:
            client = fixture_client(RECORDED, tmp)
            r = server.live_trace("00519500", 10, client, sdn_list())
            self.assertTrue(r["live"])
            self.assertEqual(r["registry_note"], "Registry lists owners above 25% only")
            self.assertTrue(r["sanctions_list"]["checked"])
            self.assertEqual(r["company_id"], "ch:00519500")
            self.assertEqual(r["verdict"], "not_blocked")
            self.assertEqual(r["notes"], ["TESCO PLC: " + ch.LISTED_NOTE])
            self.assertEqual(len(r["graph"]["nodes"]), 3)
            r = server.live_trace("00519500", 10, client, None, "download failed (x)")
            self.assertFalse(r["sanctions_list"]["checked"])
            self.assertEqual(r["verdict"], "unsure")
            self.assertIsNone(server.live_trace("12345678", 10, client, sdn_list()))

    def test_http_endpoint_requires_key(self):
        import threading
        import urllib.error
        import urllib.request

        import server
        saved = os.environ.pop("COMPANIES_HOUSE_API_KEY", None)
        self.addCleanup(lambda: saved and os.environ.__setitem__("COMPANIES_HOUSE_API_KEY", saved))
        srv = server.make_server(0, "127.0.0.1")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/trace/live/00445790")
        self.assertEqual(cm.exception.code, 503)
        cm.exception.close()


if __name__ == "__main__":
    unittest.main()
