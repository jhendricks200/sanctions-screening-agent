import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import offshore_leaks  # noqa: E402
from graph import Graph  # noqa: E402
from tracer import trace  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = Graph.load(os.path.join(HERE, "sample_graph.json"))
CASE_TARGETS = ["a_target", "b_target", "c_target", "d_target", "e_target", "f_a", "g_target"]


def match_everything(queries):
    return {
        k: {"result": [{"id": "1", "name": n.upper(), "score": 100.0,
                        "description": "Entity node extracted from the Panama Papers data."}]}
        for k, n in queries.items()
    }


class OffshoreLeaks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_threshold_and_shape(self):
        def fetch(queries):
            return {"q0": {"result": [
                {"id": "11", "name": "ACME LTD", "score": 92.5,
                 "description": "Entity node extracted from the Panama Papers data."},
                {"id": "12", "name": "ACME TWO", "score": 55.0, "description": ""},
            ]}}
        out = offshore_leaks.risk_signals(["Acme"], fetch=fetch, cache_dir=self.tmp.name)
        self.assertEqual(out, {"Acme": [{
            "name": "Acme", "matched_entity": "ACME LTD", "dataset": "Panama Papers",
            "url": "https://offshoreleaks.icij.org/nodes/11", "score": 92.5}]})

    def test_cache_avoids_second_fetch(self):
        calls = []

        def fetch(queries):
            calls.append(queries)
            return match_everything(queries)
        offshore_leaks.risk_signals(["Acme"], fetch=fetch, cache_dir=self.tmp.name)
        offshore_leaks.risk_signals(["Acme"], fetch=fetch, cache_dir=self.tmp.name)
        self.assertEqual(len(calls), 1)

    def test_fetch_failure_returns_no_signals(self):
        def fetch(queries):
            raise OSError("down")
        self.assertEqual(
            offshore_leaks.risk_signals(["Acme"], fetch=fetch, cache_dir=self.tmp.name), {})

    def test_signals_never_change_verdict_or_sums(self):
        import json
        import threading
        import urllib.request

        import server

        srv = server.make_server(0, "127.0.0.1")
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}") as r:
                return json.loads(r.read())

        original = offshore_leaks.http_fetch, offshore_leaks.CACHE_DIR
        offshore_leaks.http_fetch = match_everything
        offshore_leaks.CACHE_DIR = self.tmp.name
        self.addCleanup(lambda: setattr(offshore_leaks, "http_fetch", original[0]))
        self.addCleanup(lambda: setattr(offshore_leaks, "CACHE_DIR", original[1]))
        # graph_signals reads CACHE_DIR through its default; pass it explicitly via wrapper
        real = offshore_leaks.risk_signals
        offshore_leaks.risk_signals = lambda names, **kw: real(
            names, cache_dir=self.tmp.name, **kw)
        self.addCleanup(lambda: setattr(offshore_leaks, "risk_signals", real))

        for target in CASE_TARGETS:
            for depth in (3, 10):
                path = f"/api/trace/{target}?max_depth={depth}"
                without = get(path)
                risk = get(f"/api/risk/{target}")
                self.assertTrue(risk["signals"], target)
                with_signals = get(path)
                self.assertEqual(without, with_signals, target)
                self.assertEqual(without, {**without, **trace(target, SAMPLE, depth)}, target)

    def test_tracer_does_not_read_risk_signals(self):
        with open(os.path.join(HERE, "tracer.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("offshore", src.lower())
        self.assertNotIn("risk", src.lower())


if __name__ == "__main__":
    unittest.main()
