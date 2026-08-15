"""Circulation graph queries, especially passes_through_social."""

from __future__ import annotations

from floorplan_analysis.graph import SpaceGraph
from floorplan_analysis.schemas import Opening


def opening(a: str, b: str, kind: str = "swing_door") -> Opening:
    return Opening.model_validate({"from": a, "to": b, "kind": kind, "confidence": 0.9})


def test_distance_and_disconnection():
    graph = SpaceGraph.build(["a", "b", "c", "island"], [opening("a", "b"), opening("b", "c")])
    assert graph.distance("a", "b") == 1
    assert graph.distance("a", "c") == 2
    assert graph.distance("a", "a") == 0
    # Disconnected is unknown, not zero — the coverage gate depends on this.
    assert graph.distance("a", "island") is None
    assert graph.distance("a", "nonexistent") is None


def test_openings_referencing_unknown_ids_are_dropped():
    """Pass A owns the space vocabulary; Pass B cannot invent nodes."""
    graph = SpaceGraph.build(["a", "b"], [opening("a", "b"), opening("b", "ghost")])
    assert graph.nodes == {"a", "b"}
    assert graph.degree("b") == 1


def test_split_plan_detected():
    """master -- living -- hall -- bedroom2: every route crosses the living room."""
    zones = {
        "master": "private", "bedroom2": "private",
        "living": "social", "hall": "circulation",
    }
    graph = SpaceGraph.build(
        list(zones),
        [opening("master", "living"), opening("living", "hall"), opening("hall", "bedroom2")],
    )
    assert graph.passes_through_social("master", "bedroom2", zones) is True


def test_shared_hall_is_not_a_split_plan():
    """Both bedrooms hang off the same hall, so no social space is crossed."""
    zones = {
        "master": "private", "bedroom2": "private",
        "living": "social", "hall": "circulation",
    }
    graph = SpaceGraph.build(
        list(zones),
        [
            opening("master", "hall"),
            opening("bedroom2", "hall"),
            opening("hall", "living"),
        ],
    )
    assert graph.passes_through_social("master", "bedroom2", zones) is False


def test_passes_through_social_is_none_when_disconnected():
    zones = {"master": "private", "bedroom2": "private"}
    graph = SpaceGraph.build(list(zones), [])
    assert graph.passes_through_social("master", "bedroom2", zones) is None


def test_pass_through_rooms_ignores_circulation():
    zones = {
        "entry": "circulation", "hall": "circulation",
        "study": "other", "bedroom": "private",
    }
    graph = SpaceGraph.build(
        list(zones),
        [opening("entry", "hall"), opening("hall", "study"), opening("study", "bedroom")],
    )
    # You cross the study to reach the bedroom; the hall does not count.
    assert graph.pass_through_rooms("entry", "bedroom", zones) == ["study"]


def test_pass_through_rooms_empty_for_direct_connection():
    zones = {"hall": "circulation", "bedroom": "private"}
    graph = SpaceGraph.build(list(zones), [opening("hall", "bedroom")])
    assert graph.pass_through_rooms("hall", "bedroom", zones) == []


def test_component_follows_only_the_named_kinds():
    graph = SpaceGraph.build(
        ["kitchen", "dining", "living", "study"],
        [
            opening("kitchen", "dining", "open_boundary"),
            opening("dining", "living", "open_boundary"),
            opening("living", "study", "swing_door"),
        ],
    )
    assert graph.component("kitchen", {"open_boundary"}) == {"kitchen", "dining", "living"}
