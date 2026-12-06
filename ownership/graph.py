import json
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Node:
    id: str
    name: str
    kind: str
    sanctioned: bool = False
    source: str = ""
    note: str = ""
    unchecked: bool = False
    stop_reason: str = ""
    sdn_match: dict = None
    possible_match: bool = False
    listed: str = ""


@dataclass(frozen=True)
class Edge:
    owner: str
    owned: str
    pct_low: float
    pct_high: float
    source: str = ""


@dataclass
class Graph:
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)

    def __post_init__(self):
        self._owners = {}
        for e in self.edges:
            self._owners.setdefault(e.owned, []).append(e)

    @classmethod
    def from_dict(cls, data):
        nodes = {}
        for n in data.get("nodes", []):
            node = Node(
                id=n["id"],
                name=n["name"],
                kind=n["kind"],
                sanctioned=bool(n.get("sanctioned", False)),
                source=n.get("source", ""),
                note=n.get("note", ""),
                unchecked=bool(n.get("unchecked", False)),
                stop_reason=n.get("stop_reason", ""),
                sdn_match=n.get("sdn_match"),
                possible_match=bool(n.get("possible_match", False)),
                listed=n.get("listed", ""),
            )
            if node.kind not in ("person", "company"):
                raise ValueError(f"node {node.id}: kind must be person or company")
            if node.id in nodes:
                raise ValueError(f"duplicate node id {node.id}")
            nodes[node.id] = node

        edges = []
        for e in data.get("edges", []):
            low = e["pct_low"] if "pct_low" in e else e["pct"]
            high = e.get("pct_high", low)
            if not 0 <= low <= high <= 100:
                raise ValueError(f"edge {e['owner']}->{e['owned']}: need 0 <= low <= high <= 100")
            for end in ("owner", "owned"):
                if e[end] not in nodes:
                    raise ValueError(f"edge references unknown node {e[end]}")
            edges.append(Edge(e["owner"], e["owned"], low, high, e.get("source", "")))
        return cls(nodes, edges)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    def owners_of(self, node_id):
        return self._owners.get(node_id, [])

    def companies(self):
        return [n for n in self.nodes.values() if n.kind == "company"]

    def ancestors(self, node_id):
        """Ids of node_id and everything that owns it, directly or not."""
        seen = {node_id}
        stack = [node_id]
        while stack:
            for e in self.owners_of(stack.pop()):
                if e.owner not in seen:
                    seen.add(e.owner)
                    stack.append(e.owner)
        return seen
