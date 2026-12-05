"""OFAC 50 Percent Rule ownership trace. Deterministic; no model involved.

Node status:
  blocked           sanctioned, or sum of low ends of stakes held by blocked owners >= 50
  possibly_blocked  low sum < 50 but high sum >= 50
  not_blocked       otherwise
High sum = high ends of stakes held by blocked or possibly_blocked owners,
plus any stake that is unaccounted for (owners sum to less than 100%).
An owner with no owner data, or cut off by max_depth, is possibly_blocked.
"""

THRESHOLD = 50
DEFAULT_MAX_DEPTH = 10

VERDICT = {"blocked": "blocked", "possibly_blocked": "unsure", "not_blocked": "not_blocked",
           "listed_company": "not_blocked"}


def trace(company_id, graph, max_depth=DEFAULT_MAX_DEPTH):
    if company_id not in graph.nodes:
        raise KeyError(company_id)

    steps = []
    stopped = []
    blocked_nodes = []
    nodes = {}
    notes = []

    def step(action, node, depth, **extra):
        steps.append({"i": len(steps), "action": action, "node": node, "depth": depth, **extra})

    def stop(reason):
        if reason not in stopped:
            stopped.append(reason)

    def result(nid, status, low, high, paths=()):
        nodes.setdefault(nid, {"status": status, "low": low, "high": high})
        return {"status": status, "low": low, "high": high, "paths": list(paths)}

    def visit(nid, depth, on_path, via):
        node = graph.nodes[nid]
        extra = {"via": via} if via else {}

        if node.sanctioned:
            step("sanctioned", nid, depth, status="blocked", low=100, high=100, **extra)
            blocked_nodes.append(nid)
            return result(nid, "blocked", 100, 100, [[nid]])

        if node.kind == "person" and not node.unchecked and not node.possible_match:
            step("clear", nid, depth, status="not_blocked", low=0, high=0, **extra)
            return result(nid, "not_blocked", 0, 0)

        if node.unchecked:
            stop(f"sanctions not checked for {node.name} ({nid})")
            step("stop", nid, depth, reason="sanctions_not_checked",
                 status="possibly_blocked", low=0, high=100, **extra)
            return result(nid, "possibly_blocked", 0, 100)

        if node.possible_match:
            stop(f"possible name match, DOB not confirmed ({node.name}, {nid})")
            step("stop", nid, depth, reason="possible_match",
                 status="possibly_blocked", low=0, high=100, **extra)
            return result(nid, "possibly_blocked", 0, 100)

        if node.listed:
            notes.append(f"{node.name}: {node.listed}")
            step("listed", nid, depth, status="listed_company", low=0, high=0,
                 detail=node.listed, **extra)
            return result(nid, "listed_company", 0, 0)

        step("visit", nid, depth, **extra)
        owners = graph.owners_of(nid)

        if not owners:
            if node.stop_reason:
                stop(f"{node.stop_reason} ({node.name}, {nid})")
                step("stop", nid, depth, reason="custom", detail=node.stop_reason,
                     status="possibly_blocked", low=0, high=100)
            else:
                stop(f"no owner data for {node.name} ({nid})")
                step("stop", nid, depth, reason="no_owner_data",
                     status="possibly_blocked", low=0, high=100)
            return result(nid, "possibly_blocked", 0, 100)

        if depth >= max_depth:
            stop(f"max_depth {max_depth} reached at {node.name} ({nid})")
            step("stop", nid, depth, reason="max_depth",
                 status="possibly_blocked", low=0, high=100)
            return result(nid, "possibly_blocked", 0, 100)

        low = high = 0
        paths = []
        on_path = on_path | {nid}
        for e in owners:
            edge = {"owner": e.owner, "owned": e.owned,
                    "pct_low": e.pct_low, "pct_high": e.pct_high}
            if e.owner in on_path:
                stop(f"cycle: {graph.nodes[e.owner].name} ({e.owner}) already on path to {node.name} ({nid})")
                step("cycle", e.owner, depth + 1, via=edge)
                continue
            child = visit(e.owner, depth + 1, on_path, edge)
            if child["status"] == "blocked":
                low += e.pct_low
                high += e.pct_high
                paths.extend(p + [nid] for p in child["paths"])
            elif child["status"] == "possibly_blocked":
                high += e.pct_high

        unaccounted = max(0, 100 - sum(e.pct_high for e in owners))
        if unaccounted:
            high += unaccounted
            stop(f"unaccounted stake {unaccounted:g}% in {node.name} ({nid})")
            step("unaccounted", nid, depth, pct=unaccounted)

        if low >= THRESHOLD:
            status = "blocked"
            blocked_nodes.append(nid)
        else:
            paths = []
            status = "possibly_blocked" if high >= THRESHOLD else "not_blocked"
        step("resolve", nid, depth, status=status, low=low, high=high)
        return result(nid, status, low, high, paths)

    top = visit(company_id, 0, frozenset(), None)
    if graph.nodes[company_id].sanctioned or graph.nodes[company_id].kind == "person":
        step("resolve", company_id, 0, status=top["status"], low=top["low"], high=top["high"])

    return {
        "verdict": VERDICT[top["status"]],
        "sanctioned_pct_low": top["low"],
        "sanctioned_pct_high": top["high"],
        "blocked_nodes": blocked_nodes,
        "triggering_paths": top["paths"],
        "stopped": stopped,
        "notes": notes,
        "nodes": nodes,
        "steps": steps,
    }
