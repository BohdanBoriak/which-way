from fractions import Fraction
from math import nextafter

import pytest

from app.engines.contracts import RoadClockEdge
from app.engines.routing import RoutePath, earliest_route
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode


POSITIONS = {
    "A": (24.001, 49.001),
    "B": (24.002, 49.002),
    "C": (24.003, 49.003),
    "D": (24.004, 49.004),
}
MIDPOINT = (24.0015, 49.0014)


def road(edge_id, start, end, travel, *, middle=(), tags=None):
    return RoadEdge(
        edge_id=edge_id, from_node_id=start, to_node_id=end, length_m=100, speed_m_s=10,
        travel_time_s=travel, speed_basis="synthetic", tags=tags or {},
        coordinates=(POSITIONS[start], *middle, POSITIONS[end]),
    )


def graph(*edges):
    return RoadNetwork(
        source_id="test_roads",
        nodes=tuple(RoadNode(node_id=key, position=position) for key, position in POSITIONS.items()),
        edges=edges,
    )


def clear(edge_id):
    return RoadClockEdge(edge_id, "not_affected_within_horizon", None, None)


def affected(edge_id, lower, upper=None):
    return RoadClockEdge(edge_id, "predicted_affected", None, None, lower, upper)


def unknown(edge_id, *, burned=False):
    return RoadClockEdge(edge_id, "unknown", None, None, burned_area_restricted=burned)


def route(network, exposures, *, start="A", goals=None, departure=0, horizon=200, margin=60):
    return earliest_route(network, exposures, start, {"D"} if goals is None else goals, Fraction(departure), horizon, margin)


def test_control_fastest_dijkstra_violates_deadline_and_adaptive_finds_detour():
    network = graph(
        road("ab", "A", "B", 10.25), road("bd", "B", "D", 10.25),
        road("ac", "A", "C", 15.25, middle=(MIDPOINT,)), road("cd", "C", "D", 15.5),
    )
    baseline = route(network, tuple(clear(edge.edge_id) for edge in network.edges))
    assert isinstance(baseline, RoutePath)
    assert baseline.edge_ids == ("ab", "bd") and baseline.duration_s == Fraction("20.5")
    # Independent hand calculation: the ordinary path exits BD at 20.5 s, so 80.5 > 75.5.
    assert baseline.duration_s + 60 > Fraction("75.5")

    adaptive = route(network, (clear("ab"), affected("bd", 75.5, 90.0), clear("ac"), affected("cd", 100.5, 110.0)))
    assert isinstance(adaptive, RoutePath)
    assert adaptive.edge_ids == ("ac", "cd")
    assert adaptive.duration_s == Fraction("30.75")
    assert adaptive.minimum_margin_s == Fraction("69.75")
    assert adaptive.distance_m == 200
    assert adaptive.coordinates == (POSITIONS["A"], MIDPOINT, POSITIONS["C"], POSITIONS["D"])


def test_strict_deadline_uses_fractional_lower_bound_and_never_upper():
    network = graph(road("ad", "A", "D", 10.25))
    assert route(network, (affected("ad", 70.25, 90.0),)) == "no_route"
    assert isinstance(route(network, (affected("ad", nextafter(70.25, 100.0), 90.0),)), RoutePath)
    assert route(network, (affected("ad", 70.25, 90.0),), departure=Fraction(1, 10)) == "no_route"


def test_directed_disconnection_and_explicit_access_rules():
    network = graph(road("ad", "A", "D", 5, tags={"oneway": "yes"}))
    assert isinstance(route(network, (clear("ad"),)), RoutePath)
    assert route(network, (clear("ad"),), start="D", goals={"A"}) == "no_route"

    network = graph(road("ad", "A", "D", 5, tags={"motorcar": "private"}))
    assert route(network, (unknown("ad"),)) == "no_route"
    network = graph(road("ad", "A", "D", 5, tags={"motorcar:forward:conditional": "yes @ (Mo-Fr)"}))
    assert route(network, (clear("ad"),)) == "no_route"


def test_imported_reverse_way_keeps_its_directed_access():
    reverse = road("osm_42_0_backward", "A", "D", 5, tags={"oneway": "-1", "motorcar:backward": "yes"})
    reverse = reverse.model_copy(update={"osm_way_id": 42})
    assert isinstance(route(graph(reverse), (clear(reverse.edge_id),)), RoutePath)


def test_fractional_times_are_summed_without_per_edge_rounding():
    network = graph(road("ab", "A", "B", 0.125), road("bd", "B", "D", 0.375))
    result = route(network, (clear("ab"), affected("bd", 1.25, 1.5)), horizon=2, margin=0.5)
    assert isinstance(result, RoutePath) and result.duration_s == Fraction(1, 2)
    assert result.minimum_margin_s == Fraction(3, 4)


def test_horizon_is_inclusive_unknown_only_when_it_can_reach_destination():
    network = graph(road("ad", "A", "D", 2.5), road("ab", "A", "B", 1.25))
    exposures = (clear("ad"), unknown("ab"))
    at_horizon = route(network, exposures, departure=Fraction("2.5"), horizon=5)
    assert isinstance(at_horizon, RoutePath)
    assert route(network, exposures, departure=Fraction("2.75"), horizon=5) == "insufficient_data"
    assert route(network, exposures, departure=6, horizon=5) == "insufficient_data"
    assert route(network, exposures, goals={"C"}, horizon=1) == "no_route"


@pytest.mark.parametrize(("exposure", "expected"), [
    (unknown("ad"), "insufficient_data"),
    (unknown("ad", burned=True), "no_route"),
    (RoadClockEdge("ad", "already_affected", None, None), "no_route"),
    (RoadClockEdge("ad", "not_affected_within_horizon", None, None, burned_area_restricted=True), "no_route"),
])
def test_unknown_and_independent_restrictions(exposure, expected):
    assert route(graph(road("ad", "A", "D", 1)), (exposure,)) == expected


def test_a_fast_unknown_edge_cannot_displace_a_supported_detour():
    network = graph(road("ad", "A", "D", 1), road("ab", "A", "B", 5), road("bd", "B", "D", 5))
    result = route(network, (unknown("ad"), clear("ab"), clear("bd")))
    assert isinstance(result, RoutePath) and result.edge_ids == ("ab", "bd")


def test_deterministic_across_equal_nodes_parallel_edges_and_input_order():
    edges = (
        road("ab_z", "A", "B", 5), road("ac", "A", "C", 5), road("cd", "C", "D", 5),
        road("ab_a", "A", "B", 5), road("bd", "B", "D", 5),
    )
    for order in (edges, edges[::-1]):
        network = graph(*order)
        exposures = tuple(clear(edge.edge_id) for edge in order)
        single = route(network, exposures)
        assert isinstance(single, RoutePath) and single.edge_ids == ("ab_a", "bd")
        multiple = route(network, exposures, goals={"B", "C"})
        assert isinstance(multiple, RoutePath) and multiple.destination_node == "B"


def test_replay_rejects_incorrect_path_evidence(monkeypatch):
    edge = road("ad", "A", "D", 1.25)
    monkeypatch.setattr("app.engines.routing._search", lambda *args: ("D", Fraction("1.125"), {"D": edge.edge_id}))
    assert route(graph(edge), (clear("ad"),)) == "insufficient_data"


def test_invalid_time_inputs_are_rejected_before_search():
    edge = road("ad", "A", "D", 1.25)
    assert route(graph(edge), (clear("ad"),), margin=-1) == "insufficient_data"
    assert route(graph(edge), (affected("ad", float("inf")),)) == "insufficient_data"
    invalid = edge.model_copy(update={"travel_time_s": 0})
    assert route(graph(invalid), (clear("ad"),)) == "insufficient_data"
