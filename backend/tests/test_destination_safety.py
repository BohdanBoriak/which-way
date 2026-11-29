"""Destinations are judged against the sealed Road Clock: routing prefers places outside the modeled spread."""

import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.engines.contracts import RoadClockEdge
from app.engines.deadlines import latest_departures
from app.engines.destination_safety import DestinationSafety, classify_destinations, fallback_allowed, hazard_clock
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.live_scenarios import LiveScenarioBuilder, destination_preference
from app.routes import RouteRequest, evaluate_route
from test_live_scenarios import LAT, LON, STEP, FakeFetch, no_network, overpass_grid, snapshot, weather  # noqa: F401
from test_road_clock_integration import terminal  # noqa: F401
from test_routes_api import live  # noqa: F401


REFERENCE = datetime(2026, 11, 27, 12, tzinfo=UTC)
# Origin O; a quick destination Q 730 m east next to a road the fire is modeled to reach; a farther one F 3.3 km north.
POSITIONS = {"O": (24.0, 49.0), "Q": (24.01, 49.0), "X": (24.02, 49.0), "F": (24.0, 49.03), "Z": (24.05, 49.05)}


def road(edge_id, start, end, travel):
    return RoadEdge(
        edge_id=edge_id, from_node_id=start, to_node_id=end, length_m=travel * 10, speed_m_s=10,
        travel_time_s=travel, speed_basis="synthetic", tags={}, coordinates=(POSITIONS[start], POSITIONS[end]),
    )


GRAPH = RoadNetwork(
    source_id="test_roads",
    nodes=tuple(RoadNode(node_id=key, position=value) for key, value in POSITIONS.items()),
    edges=(road("oq", "O", "Q", 60), road("qx", "Q", "X", 60), road("of", "O", "F", 300)),
)


def clear(edge_id):
    return RoadClockEdge(edge_id, "not_affected_within_horizon", None, None)


def affected(edge_id, lower):
    return RoadClockEdge(edge_id, "predicted_affected", None, None, lower, lower + 30)


def exposures(qx_lower=1000.0, **overrides):
    items = {"oq": clear("oq"), "qx": affected("qx", qx_lower), "of": clear("of")}
    items.update(overrides)
    return tuple(items.values())


def test_classification_uses_nearby_roads_and_coverage():
    result = classify_destinations(GRAPH, exposures(), {"Q", "F", "X", "Z"})
    assert result["Q"] == DestinationSafety("at_risk", 1000.0)
    assert result["X"] == DestinationSafety("at_risk", 1000.0)
    assert result["F"] == DestinationSafety("safe_within_horizon")
    assert result["Z"] == DestinationSafety("unknown")  # no road evidence at all
    # O is not on qx, but qx passes 730 m away: outside the 500 m radius, inside a 1 km one.
    assert classify_destinations(GRAPH, exposures(), {"O"})["O"].status == "safe_within_horizon"
    assert classify_destinations(GRAPH, exposures(), {"O"}, 1000)["O"] == DestinationSafety("at_risk", 1000.0)
    unknown = exposures(of=RoadClockEdge("of", "unknown", None, None))
    assert classify_destinations(GRAPH, unknown, {"F"})["F"].status == "unknown"
    burned = exposures(of=RoadClockEdge("of", "already_affected", None, 0, 0.0, 0.0))
    assert classify_destinations(GRAPH, burned, {"F"})["F"] == DestinationSafety("at_risk", 0.0)
    assert classify_destinations(GRAPH, exposures(), {"F", "Q"}) == classify_destinations(GRAPH, exposures(), ["Q", "F"])


def test_fallback_clearance_and_hazard_clock():
    risk = DestinationSafety("at_risk", 4000.0)
    assert fallback_allowed(risk, 400.0) and not fallback_allowed(risk, 401.0)
    assert fallback_allowed(risk, 3900.0, 60, 0.0) and not fallback_allowed(risk, 3941.0, 60, 0.0)
    assert fallback_allowed(DestinationSafety("safe_within_horizon"), 1e9)
    assert hazard_clock(REFERENCE, 4019.9) == "13:06 UTC"


@pytest.fixture
def clock(live):
    _, repository, _, _, forecast_id = live
    demo = repository.load_road_clock(forecast_id)
    template = demo.snapshot.destinations[0]

    def place(destination_id, node, name):
        return template.model_copy(update={
            "destination_id": destination_id, "name": name,
            "position": template.position.model_copy(update={"coordinates": POSITIONS[node]}),
        })

    destinations = (place("destination_quick", "Q", "Quick village"), place("destination_far", "F", "Far town"))
    inputs = demo.snapshot.inputs.model_copy(update={"road_network": GRAPH})
    snapshot = demo.snapshot.model_copy(update={"inputs": inputs, "destinations": destinations})
    return replace(demo, snapshot=snapshot, edges=exposures(), horizon_s=10800)


def command(clock, **changes):
    return RouteRequest.model_validate({
        "incident_id": "incident_test",
        "forecast_id": clock.forecast_id, "origin": {"type": "Point", "coordinates": list(POSITIONS["O"])},
        "departure_time": "2026-11-27T12:00:00Z", "travel_mode": "driving", **changes,
    })


def only(clock, destination_id):
    kept = tuple(item for item in clock.snapshot.destinations if item.destination_id == destination_id)
    return replace(clock, snapshot=clock.snapshot.model_copy(update={"destinations": kept}))


def test_routing_prefers_the_farther_safe_destination(clock):
    result = evaluate_route(command(clock), clock, 60)
    assert result.status == "route_found" and result.destination.destination_id == "destination_far"
    assert result.duration_s == 300
    assert any(item.startswith("Destination chosen outside the modeled fire spread within the 3 h forecast")
               for item in result.warnings)
    assert evaluate_route(command(clock), clock, 60) == result


def test_at_risk_fallback_with_ample_clearance_warns(clock):
    clock = replace(only(clock, "destination_quick"), edges=exposures(qx_lower=5000.0))
    result = evaluate_route(command(clock), clock, 60)
    assert result.status == "route_found" and result.destination.destination_id == "destination_quick"
    assert "No destination outside the modeled fire spread is reachable within the 3 h forecast." in result.warnings
    assert "Destination Quick village may be reached by the modeled fire at 13:23 UTC; continue beyond it if possible." \
        in result.warnings


def test_last_resort_destination_gets_a_strong_warning_and_never_one_reached_before_arrival(clock):
    tight = only(clock, "destination_quick")
    result = evaluate_route(command(tight), tight, 60)
    assert result.status == "route_found"
    assert any("only 15 min after the estimated arrival; do not stay there" in item for item in result.warnings)

    # The hazard reaches the road next to Q 100 s after departure: arrival at 60 s plus the 60 s margin is too late.
    hopeless = replace(tight, edges=exposures(qx_lower=100.0))
    refused = evaluate_route(command(hopeless), hopeless, 60)
    assert refused.status == "no_route" and "less than 60 min after arrival" in refused.reason
    assert any("before or right after the estimated arrival" in item for item in refused.warnings)

    # With a safe alternative, the ample-clearance at-risk place is skipped as well.
    both = replace(clock, edges=exposures(qx_lower=5000.0))
    assert evaluate_route(command(both), both, 60).destination.destination_id == "destination_far"


def test_explicit_destination_is_honoured_with_the_risk_warning(clock):
    result = evaluate_route(command(clock, destination_id="destination_quick"), clock, 60)
    assert result.status == "route_found" and result.destination.destination_id == "destination_quick"
    assert any(item.startswith("Destination Quick village may be reached by the modeled fire at 12:16 UTC, only 15 min")
               for item in result.warnings)
    far = evaluate_route(command(clock, destination_id="destination_far"), clock, 60)
    assert far.destination.destination_id == "destination_far"
    assert any(item.startswith("Destination chosen outside") for item in far.warnings)


def test_deadlines_apply_the_destination_hazard():
    def latest(goals, edges):
        result = {item.node_id: item for item in latest_departures(GRAPH, edges, goals, REFERENCE, 3600, 60)}
        return (result["O"].latest_departure - REFERENCE).total_seconds()

    # Q's own approach oq is clear, yet Q is next to qx: arrive by 1000 - 60 s, so leave O by 880 s.
    assert latest({"Q"}, exposures()) == 880
    assert latest({"Q", "F"}, exposures()) == 3300  # the safe destination F stays reachable longer
    assert {item.status for item in latest_departures(GRAPH, exposures(qx_lower=50.0), {"Q"}, REFERENCE, 3600, 60)
            if item.node_id == "O"} == {"no_route"}


def test_destination_preference_by_wind_sector():
    fire = (LON, LAT)
    east, west, north = (LON + 0.07, LAT), (LON - 0.07, LAT), (LON, LAT + 0.05)
    # Wind from the west (270 deg) drives the fire east.
    assert destination_preference(fire, east, 5000, 270, 3.0) is None
    assert destination_preference(fire, east, 11000, 270, 3.0) == 2
    assert destination_preference(fire, west, 5000, 270, 3.0) == 0
    assert destination_preference(fire, north, 5500, 270, 3.0) == 0
    assert destination_preference(fire, north, 3500, 270, 3.0) == 3
    assert destination_preference(fire, west, 2500, 270, 3.0) is None
    assert destination_preference(fire, east, 5000, 270, 0.2) == 0  # calm: no wind sector


def test_live_builder_prefers_upwind_and_crosswind_places():
    elements = [item for item in json.loads(overpass_grid())["elements"] if "place" not in item.get("tags", {})]
    for number, (i, j, kind) in enumerate(((5, 0, "town"), (-5, 0, "village"), (0, 5, "village"), (0, -5, "village"))):
        elements.append({
            "type": "node", "id": 950 + number, "lat": LAT + j * STEP + 0.0004, "lon": LON + i * STEP * 1.5 + 0.0004,
            "tags": {"place": kind, "name": ("Downwind town", "Upwind village", "North village", "South village")[number]},
        })
    fetch = FakeFetch(roads=json.dumps({"elements": elements}).encode(), wind=weather())  # wind from 270 deg
    scenario = LiveScenarioBuilder(fetch).build((snapshot(),), (LON + 0.01, LAT))
    names = {item.name for item in scenario.evacuation_points}
    assert "Downwind town" not in names
    assert names == {"Upwind village", "North village", "South village"}


def test_nearest_detection_distance():
    from app.engines.destination_safety import nearest_detection_m
    from app.geodata.models import Point

    spot = Point(type="Point", coordinates=(24.0, 49.0091))  # ~1 km north of O, beside the road O-F
    assert nearest_detection_m((POSITIONS["O"], POSITIONS["F"]), [spot]) == pytest.approx(0, abs=1)
    assert nearest_detection_m((POSITIONS["O"], POSITIONS["Q"]), [spot]) == pytest.approx(1006, abs=5)
    assert nearest_detection_m((POSITIONS["Q"],), [spot]) > 1000
    assert nearest_detection_m((POSITIONS["O"],), []) is None


def test_current_route_close_to_a_detection_is_flagged(clock):
    from app.geodata.models import Observation

    def current(edges_clock, spot):
        observation = Observation.model_validate({
            "observation_id": "firms_test_001", "source_id": "firms_test", "observed_at": "2026-11-27T11:00:00Z",
            "observation_type": "active_fire", "provenance": "observed",
            "geometry": {"type": "Point", "coordinates": spot},
        })
        inputs = edges_clock.snapshot.inputs.model_copy(update={"scenario_type": "current", "observations": (observation,)})
        destinations = tuple(
            item.model_copy(update={"verification_status": "unverified", "provenance": "observed"})
            for item in edges_clock.snapshot.destinations
        )
        return replace(edges_clock, snapshot=edges_clock.snapshot.model_copy(update={"inputs": inputs, "destinations": destinations}))

    near = current(clock, [24.003, 49.015])  # ~220 m west of the road to F
    result = evaluate_route(command(near), near, 60)
    assert result.status == "route_found" and result.destination.destination_id == "destination_far"
    assert any(item.startswith("The route passes about 220 m from a satellite fire detection") for item in result.warnings)
    far = current(clock, [24.05, 48.95])
    assert not any("satellite fire detection" in item for item in evaluate_route(command(far), far, 60).warnings)


def risk_of(result):
    return result.risk.level, [(item.code, item.severity, item.at) for item in result.risk.reasons]


def test_risk_mirrors_each_destination_tier(clock):
    safe = evaluate_route(command(clock), clock, 60)
    assert risk_of(safe) == ("safe", [("outside_modeled_spread", "info", None)])

    ample = replace(only(clock, "destination_quick"), edges=exposures(qx_lower=5000.0))
    assert risk_of(evaluate_route(command(ample), ample, 60)) == ("caution", [
        ("fallback_destination", "caution", None), ("destination_at_risk", "caution", "2026-11-27T13:23:20Z"),
    ])

    tight = only(clock, "destination_quick")
    last = evaluate_route(command(tight), tight, 60)
    assert risk_of(last) == ("unsafe", [
        ("fallback_destination", "caution", None), ("destination_at_risk", "unsafe", "2026-11-27T12:16:40Z"),
    ])
    assert last.risk.reasons[1].message == "The fire may reach the destination 15 min after arrival; do not stay there."

    hopeless = replace(tight, edges=exposures(qx_lower=100.0))
    refused = evaluate_route(command(hopeless), hopeless, 60)
    assert risk_of(refused) == ("unsafe", [
        ("no_safe_route", "unsafe", None), ("destination_at_risk", "unsafe", "2026-11-27T12:01:40Z"),
    ])
    assert refused.risk.reasons[0].message == refused.reason

    explicit = evaluate_route(command(clock, destination_id="destination_quick"), clock, 60)
    assert risk_of(explicit) == ("unsafe", [("destination_at_risk", "unsafe", "2026-11-27T12:16:40Z")])

    # A side road F-Z without Road Clock coverage leaves the surroundings of F unknown; the road O-F stays clear.
    far = only(clock, "destination_far")
    graph = GRAPH.model_copy(update={"edges": (*GRAPH.edges, road("fz", "F", "Z", 600))})
    inputs = far.snapshot.inputs.model_copy(update={"road_network": graph})
    unknown = replace(far, snapshot=far.snapshot.model_copy(update={"inputs": inputs}), edges=exposures(
        fz=RoadClockEdge("fz", "unknown", None, None),
    ))
    result = evaluate_route(command(unknown), unknown, 60)
    assert result.status == "route_found"
    assert risk_of(result) == ("caution", [("destination_unknown_coverage", "caution", None)])


def test_risk_flags_detections_unverified_places_and_long_access_legs(clock):
    from app.geodata.models import Observation

    observation = Observation.model_validate({
        "observation_id": "firms_test_001", "source_id": "firms_test", "observed_at": "2026-11-27T11:00:00Z",
        "observation_type": "active_fire", "provenance": "observed",
        "geometry": {"type": "Point", "coordinates": [24.003, 49.015]},
    })
    inputs = clock.snapshot.inputs.model_copy(update={"scenario_type": "current", "observations": (observation,)})
    destinations = tuple(
        item.model_copy(update={"verification_status": "unverified", "provenance": "observed"})
        for item in clock.snapshot.destinations
    )
    near = replace(clock, snapshot=clock.snapshot.model_copy(update={"inputs": inputs, "destinations": destinations}))
    result = evaluate_route(command(near), near, 60)
    assert risk_of(result) == ("caution", [
        ("outside_modeled_spread", "info", None), ("near_active_detection", "caution", None),
        ("unverified_destination", "info", None),
    ])
    assert result.risk.reasons[1].message == "The route passes about 220 m from a satellite fire detection."

    # Attachment: a short access leg is informational, a long one raises the level to caution.
    short = evaluate_route(command(clock, origin={"type": "Point", "coordinates": [23.997, 49.0]}), clock, 60, 1500)
    assert short.origin_attachment_m < 500
    assert risk_of(short) == ("safe", [("outside_modeled_spread", "info", None), ("access_leg_unevaluated", "info", None)])
    long = evaluate_route(command(clock, origin={"type": "Point", "coordinates": [23.99, 49.0]}), clock, 60, 1500)
    assert long.origin_attachment_m > 500
    assert risk_of(long) == (
        "caution", [("outside_modeled_spread", "info", None), ("access_leg_unevaluated", "caution", None)],
    )
    assert f"{round(long.origin_attachment_m)} m" in long.risk.reasons[1].message
