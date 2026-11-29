from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest

from app.engines.contracts import RoadClockEdge
from app.engines.deadlines import latest_departures
from app.engines.explanations import compare_routes
from app.engines.routing import RoutePath
from test_routing import affected, clear, graph, road, route, unknown


REFERENCE = datetime(2026, 11, 27, 12, tzinfo=UTC)


def deadlines(network, exposures, *, goals=None, horizon=30, reference=REFERENCE, unresolved=False, radius=None):
    extra = {} if radius is None else {"safety_radius_m": radius}
    result = latest_departures(
        network, exposures, {"D"} if goals is None else goals, reference, horizon, 60, unresolved_goals=unresolved,
        **extra,
    )
    return {
        item.node_id: (item.status, (item.latest_departure - REFERENCE).total_seconds() if item.latest_departure else None)
        for item in result
    }


def test_strict_fractional_reverse_bounds_match_forward_search():
    network = graph(road("ab", "A", "B", 2.5), road("bd", "B", "D", 3.5))
    exposure = (clear("ab"), affected("bd", 76, 80))
    # C - margin = 16 open, so the open bound at A is 16 - 3.5 - 2.5 = 10.
    assert deadlines(network, exposure) == {
        "A": ("deadline_known", 9), "B": ("deadline_known", 12),
        "C": ("no_route", None), "D": ("deadline_known", 15),
    }
    for node, last in (("A", 9), ("B", 12)):
        assert isinstance(route(network, exposure, start=node, departure=last, horizon=30), RoutePath)
        assert route(network, exposure, start=node, departure=last + 1, horizon=30) == "no_route"
    assert deadlines(network, exposure, goals={"A"})["D"] == ("no_route", None)


def test_closed_horizon_and_ties_favor_inclusive_bound_for_multiple_destinations():
    network = graph(road("ab", "A", "B", 2), road("ac", "A", "C", 10))
    exposure = (affected("ab", 72, 75), clear("ac"))
    # The test nodes lie ~130 m apart, so only the edges at each destination node judge its own exposure here.
    assert deadlines(network, exposure, goals={"B"}, horizon=20, radius=0)["A"] == ("deadline_known", 9)
    assert deadlines(network, exposure, goals={"B", "C"}, horizon=20, radius=0)["A"] == ("deadline_known", 10)
    # Within the default 500 m safety radius, C is next to the threatened road ab and inherits its hazard time.
    assert deadlines(network, exposure, goals={"B", "C"}, horizon=20)["A"] == ("deadline_known", 9)
    assert isinstance(route(network, exposure, goals={"B", "C"}, departure=10, horizon=20), RoutePath)


def test_fractional_reference_quantizes_on_absolute_utc_clock():
    reference = REFERENCE + timedelta(microseconds=250_000)
    network = graph(road("ad", "A", "D", 2))
    exposure = (affected("ad", 72, 75),)
    assert deadlines(network, exposure, reference=reference)["A"] == ("deadline_known", 10)
    assert isinstance(route(network, exposure, departure=Fraction("9.75"), horizon=30), RoutePath)
    assert route(network, exposure, departure=Fraction("10.75"), horizon=30) == "no_route"
    assert deadlines(network, exposure, reference=reference, horizon=2)["A"] == ("no_route", None)


def test_unknown_shortcut_marks_uncertainty_only_when_it_can_change_a_deadline():
    network = graph(road("known", "A", "D", 7), road("possible", "A", "D", 1))
    assert deadlines(network, (clear("known"), unknown("possible")))["A"] == ("insufficient_data", None)
    assert deadlines(network, (clear("known"), unknown("possible", burned=True)))["A"] == ("deadline_known", 23)

    close = graph(road("known", "A", "D", 5.2), road("possible", "A", "D", 5.1))
    assert deadlines(close, (clear("known"), unknown("possible")), horizon=10)["A"] == ("deadline_known", 4)


def test_unresolved_destinations_and_independent_restrictions():
    network = graph(road("ad", "A", "D", 5), road("bd", "B", "D", 1, tags={"access": "private"}))
    exposure = (clear("ad"), unknown("bd"))
    assert deadlines(network, exposure)["B"] == ("no_route", None)
    assert deadlines(network, exposure, unresolved=True)["A"] == ("insufficient_data", None)
    assert deadlines(network, exposure, goals=set())["A"] == ("insufficient_data", None)


def test_operator_comparisons_replay_three_different_strategies():
    network = graph(
        road("burned", "A", "D", 1), road("direct", "A", "D", 5),
        road("ab", "A", "B", 10), road("bd", "B", "D", 10),
        road("ac", "A", "C", 15.25), road("cd", "C", "D", 15.5),
    )
    exposure = (
        unknown("burned", burned=True), RoadClockEdge("direct", "already_affected", None, None),
        clear("ab"), affected("bd", 80, 125), clear("ac"), affected("cd", 100.5, 110),
    )
    fastest, static, adaptive = compare_routes(network, exposure, "A", "D", Fraction(0), 200, 60)
    assert (fastest.outcome, fastest.duration_s, fastest.minimum_margin_s) == ("no_route", 5, -5)
    assert (fastest.first_block.code, fastest.first_block.edge_id) == ("already_affected", "direct")
    assert (static.outcome, static.duration_s, static.minimum_margin_s) == ("no_route", 20, 60)
    assert (static.first_block.code, static.first_block.edge_id, static.first_block.exit_s) == ("hazard_deadline", "bd", 20)
    assert adaptive.outcome == "route_found" and adaptive.first_block is None
    assert adaptive.duration_s == Fraction("30.75") and adaptive.minimum_margin_s == Fraction("69.75")


@pytest.mark.parametrize(("exposure", "horizon", "reason"), [
    (unknown("ad"), 10, "coverage_unknown"), (clear("ad"), 2, "horizon_exceeded"),
])
def test_computed_baseline_reports_uncertainty_and_never_overrides_adaptive(exposure, horizon, reason):
    network = graph(road("ad", "A", "D", 5))
    fastest, static, adaptive = compare_routes(network, (exposure,), "A", "D", Fraction(0), horizon, 60)
    assert all(item.outcome == "insufficient_data" for item in (fastest, static, adaptive))
    assert fastest.first_block.code == static.first_block.code == reason
    assert adaptive.duration_s is None
