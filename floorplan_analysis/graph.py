"""Circulation graph over the extracted openings.

Small enough (a dozen nodes) that hand-rolled BFS beats pulling in a graph
library. Every query returns None rather than a number when the answer is
genuinely unknown — a disconnected pair is not distance zero, and the coverage
gate depends on being able to tell those apart.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .schemas import TRAVERSABLE_KINDS, Opening

# Zones a route may cross without that counting against the plan. Circulation
# exists to be walked through, and so, in practice, does a social space: getting
# to the bedroom corridor by crossing the پذیرایی or the هال is how an ordinary
# Iranian apartment is laid out, and it is not the fault the pass-through rule
# is looking for. What the rule is looking for is being forced through someone's
# bedroom, a bathroom, or a laundry — a room whose whole point is that it is not
# a thoroughfare.
TRANSIT_ZONES: frozenset[str] = frozenset({"circulation", "social"})


@dataclass
class SpaceGraph:
    nodes: set[str] = field(default_factory=set)
    # id -> {neighbour_id -> set of opening kinds joining them}
    adjacency: dict[str, dict[str, set[str]]] = field(default_factory=dict)

    @classmethod
    def build(cls, node_ids: list[str], openings: list[Opening]) -> "SpaceGraph":
        graph = cls(nodes=set(node_ids))
        graph.adjacency = {n: {} for n in node_ids}
        for opening in openings:
            a, b = opening.from_, opening.to
            # Openings referencing unknown ids are dropped rather than inventing
            # nodes; Pass A owns the space vocabulary.
            if a not in graph.nodes or b not in graph.nodes or a == b:
                continue
            if opening.kind not in TRAVERSABLE_KINDS:
                continue
            graph.adjacency[a].setdefault(b, set()).add(opening.kind)
            graph.adjacency[b].setdefault(a, set()).add(opening.kind)
        return graph

    # --- basic queries -------------------------------------------------------

    def neighbours(self, node: str) -> dict[str, set[str]]:
        return self.adjacency.get(node, {})

    def degree(self, node: str) -> int:
        return len(self.adjacency.get(node, {}))

    def kinds_between(self, a: str, b: str) -> set[str]:
        return self.adjacency.get(a, {}).get(b, set())

    def connected(self, a: str, b: str) -> bool:
        return b in self.adjacency.get(a, {})

    # --- traversal -----------------------------------------------------------

    def shortest_path(
        self, a: str, b: str, exclude: set[str] | None = None
    ) -> list[str] | None:
        """BFS path from a to b, optionally routing around `exclude`."""
        if a not in self.nodes or b not in self.nodes:
            return None
        blocked = (exclude or set()) - {a, b}
        if a == b:
            return [a]

        previous: dict[str, str] = {a: a}
        queue = deque([a])
        while queue:
            current = queue.popleft()
            for neighbour in self.adjacency.get(current, {}):
                if neighbour in previous or neighbour in blocked:
                    continue
                previous[neighbour] = current
                if neighbour == b:
                    path = [b]
                    while path[-1] != a:
                        path.append(previous[path[-1]])
                    return list(reversed(path))
                queue.append(neighbour)
        return None

    def distance(self, a: str, b: str) -> int | None:
        """Hop count over openings. None when the two are not connected at all."""
        path = self.shortest_path(a, b)
        return None if path is None else len(path) - 1

    def passes_through_social(
        self, a: str, b: str, zone_of: dict[str, str | None]
    ) -> bool | None:
        """True when *every* route from a to b crosses a social space.

        Rather than enumerating simple paths, delete the social spaces and ask
        whether any route survives. If none does, every route must have used
        one. Cheaper, and it cannot miss a path the enumeration would have
        capped out on.

        Returns None when a and b are not connected at all — that is unknown,
        not a split plan.
        """
        if self.shortest_path(a, b) is None:
            return None
        social = {n for n in self.nodes if zone_of.get(n) == "social"}
        return self.shortest_path(a, b, exclude=social) is None

    def pass_through_rooms(
        self, a: str, b: str, zone_of: dict[str, str | None]
    ) -> list[str]:
        """Rooms you are forced through on the shortest route from a to b.

        Only spaces outside `TRANSIT_ZONES` count: these are the rooms you walk
        *through* to get somewhere else that had no business being a route at
        all, which is the thing that makes a bedroom feel like a corridor.
        Crossing a hall or a living room is not that.
        """
        path = self.shortest_path(a, b)
        if path is None or len(path) <= 2:
            return []
        return [n for n in path[1:-1] if zone_of.get(n) not in TRANSIT_ZONES]

    def component(self, start: str, allowed_kinds: set[str]) -> set[str]:
        """Nodes reachable from `start` using only the given opening kinds."""
        if start not in self.nodes:
            return set()
        seen = {start}
        queue = deque([start])
        while queue:
            current = queue.popleft()
            for neighbour, kinds in self.adjacency.get(current, {}).items():
                if neighbour in seen or not (kinds & allowed_kinds):
                    continue
                seen.add(neighbour)
                queue.append(neighbour)
        return seen
