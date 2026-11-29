"""Route summary (road types, distance to the fire) and distances on operator comparisons."""

from datetime import UTC, datetime
from fractions import Fraction
from math import fsum
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import route_summary
from app.engines.contracts import RoadClockEdge
from app.engines.explanations import compare_routes
from app.geodata.models import RoadEdge
from app.main import create_app
from app.route_summary import fire_area, road_type, road_types
from test_evacuation_engines import affected, clear, graph, road, unknown
from test_forecast_inputs import incident
from test_road_clock_integration import submit, terminal  # noqa: F401
from test_routes_api import DESTINATION, request_for
from test_walking_routes import options_body, walkable  # noqa: F401


def edge(highway=None, *, length=100.0, modes=frozenset({"driving"})):
    return RoadEdge(
        edge_id="e", from_node_id="a", to_node_id="b", coordinates=((24.0, 49.0), (24.001, 49.0)),
        length_m=length, speed_m_s=10, travel_time_s=length / 10, speed_basis="synthetic",
        tags={} if highway is None else {"highway": highway}, modes=modes,
        walking_time_s=length / 1.2 if "walking" in modes else None,
    )


@pytest.mark.parametrize(("highway", "kind"), [
    *((value, "paved_road") for value in (
        "motorway", "trunk_link", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
        "service",
    )),
    ("track", "unpaved_road"),
    *((value, "path") for value in ("path", "footway", "pedestrian", "cycleway", "bridleway")),
    ("steps", "steps"),
])
def test_osm_highway_classes_map_to_road_types(highway, kind):
    assert road_type(edge(highway, modes=frozenset({"walking"}))) == kind


def test_untagged_edges_follow_their_modes():
    assert road_type(edge()) == "paved_road"
    assert road_type(edge(modes=frozenset({"driving", "walking"}))) == "paved_road"
    assert road_type(edge(modes=frozenset({"walking"}))) == "path"
    assert road_type(edge("unknown_class", modes=frozenset({"walking"}))) == "path"


def test_road_types_sum_per_type_longest_first_and_match_the_distance():
    edges = [
        edge("residential", length=812.34), edge("track", length=1200.06), edge("service", length=500.02),
        edge("footway", length=33.3), edge("path", length=0.01), edge("steps", length=12.0),
    ]
    summary = road_types(edges)
    assert [(item.type, item.distance_m) for item in summary] == [
        ("paved_road", 1312.4), ("unpaved_road", 1200.1), ("path", 33.3), ("steps", 12.0),
    ]
    assert abs(fsum(item.distance_m for item in summary) - fsum(item.length_m for item in edges)) <= 1
    assert road_types([]) == ()


def clock(observations=()):
    inputs = SimpleNamespace(metric_crs="EPSG:32635", observations=observations)
    return SimpleNamespace(
        forecast_id="forecast_test", snapshot=SimpleNamespace(inputs=inputs),
        reference_time=datetime(2026, 11, 27, 12, tzinfo=UTC),
    )


def test_distance_to_frames_and_fire_observations_is_metric():
    square = {"type": "Polygon", "coordinates": [[
        [23.999, 48.999], [24.001, 48.999], [24.001, 49.001], [23.999, 49.001], [23.999, 48.999],
    ]]}
    fire = fire_area(clock(), [square])
    # 0.009 degrees of latitude north of the square's edge is about 1000 m.
    assert fire.distance_m(((23.99, 49.01), (24.01, 49.01))) == pytest.approx(1000.6, abs=2)
    assert fire.distance_m(((23.99, 49.0), (24.01, 49.0))) == 0
    assert fire.distance_m(((24.0, 49.0),)) == 0
    detection = SimpleNamespace(
        observation_type="active_fire", observed_at=datetime(2026, 11, 27, 11, tzinfo=UTC),
        geometry=SimpleNamespace(model_dump=lambda mode: {"type": "Point", "coordinates": [24.0, 49.02]}),
    )
    later = SimpleNamespace(
        observation_type="active_fire", observed_at=datetime(2026, 11, 27, 13, tzinfo=UTC),
        geometry=SimpleNamespace(model_dump=lambda mode: {"type": "Point", "coordinates": [24.0, 49.011]}),
    )
    both = fire_area(clock((detection, later)), [square])
    assert both.distance_m(((24.0, 49.018),)) == pytest.approx(222.4, abs=1)
    assert fire_area(clock((later,))) is None
    assert fire_area(clock()) is None


def test_operator_comparisons_carry_the_distance_of_every_computed_path():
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
    # Each test road is 100 m: the blocked fastest and static paths still report their computed length.
    assert (fastest.outcome, fastest.distance_m) == ("no_route", 100)
    assert (static.outcome, static.distance_m) == ("no_route", 200)
    assert (adaptive.outcome, adaptive.distance_m) == ("route_found", 200)
    missing = compare_routes(graph(road("ab", "A", "B", 1)), (clear("ab"),), "A", "D", Fraction(0), 200, 60)
    assert all(item.distance_m is None for item in missing)


def check_summary(body):
    summary = body["route_summary"]
    assert abs(fsum(item["distance_m"] for item in summary["road_types"]) - body["distance_m"]) <= 1
    lengths = [item["distance_m"] for item in summary["road_types"]]
    assert lengths == sorted(lengths, reverse=True) and all(value > 0 for value in lengths)
    return summary


def test_options_carry_route_summary_for_both_modes_near_the_modeled_fire(walkable):  # noqa: F811
    client, incident_id, forecast_id = walkable
    body = client.post("/api/routes/options", json=options_body(incident_id, forecast_id, destination_id=DESTINATION))
    body = body.json()
    for mode in ("driving", "walking"):
        assert body[mode]["status"] == "route_found", body[mode]
        summary = check_summary(body[mode])
        # Synthetic demo edges carry no OSM tags and are drivable.
        assert [item["type"] for item in summary["road_types"]] == ["paved_road"]
        # The demo route runs into the area the modeled fire reaches within the horizon.
        assert summary["min_distance_to_fire_m"] < 100
        assert summary["destination_distance_to_fire_m"] >= summary["min_distance_to_fire_m"]
    assert body["driving"]["route_summary"] == body["walking"]["route_summary"]


def test_fire_comes_from_published_frames_and_is_built_once(walkable, monkeypatch):  # noqa: F811
    client, incident_id, forecast_id = walkable
    calls = []
    original = route_summary.fire_area
    monkeypatch.setattr(route_summary, "fire_area", lambda *args: calls.append(args) or original(*args))
    for mode in ("driving", "walking", "driving"):
        body = client.post("/api/routes", json=request_for(incident_id, forecast_id, travel_mode=mode)).json()
        # The synthetic demo has no fire observation, so a distance proves the published frames were read.
        assert "min_distance_to_fire_m" in body["route_summary"]
    assert len(calls) == 1


def test_explanation_comparisons_report_distance(tmp_path, terminal, monkeypatch):  # noqa: F811
    monkeypatch.setenv("WHICH_WAY_EVACUATION_PREVIEW", "1")
    monkeypatch.setenv("WHICH_WAY_ROUTING_MARGIN_S", "60")
    with TestClient(create_app(tmp_path / "private", artifacts=tmp_path / "public")) as client:
        incident_id = incident(client)
        completed = submit(client, incident_id, terminal).json()
        assert completed["status"] == "completed", completed
        forecast_id = completed["forecast_id"]
        body = client.post("/api/routes?include_explanation=true", json=request_for(incident_id, forecast_id)).json()
        assert body["status"] == "route_found"
        check_summary(body)
        comparisons = body["explanation"]["comparisons"]
        assert [item["distance_m"] for item in comparisons] == [body["distance_m"]] * 3
        blocked = client.post("/api/routes?include_explanation=true", json=request_for(
            incident_id, forecast_id, departure_time="2026-11-27T12:35:11Z",
        )).json()
        assert blocked["status"] == "no_route" and "route_summary" not in blocked
        fastest = blocked["explanation"]["comparisons"][0]
        assert fastest["outcome"] == "no_route" and fastest["distance_m"] > 0
