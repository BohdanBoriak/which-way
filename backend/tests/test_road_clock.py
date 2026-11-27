"""Independent analytical and coverage cases for the continuous road exposure model."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import cos, radians, sin

import pytest
from shapely import get_coordinates
from shapely.geometry import GeometryCollection, LineString, MultiPoint, Point, Polygon, box

from app.engines.contracts import ForecastConfig, RoadExposureEvidence, SpreadRates
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.engines.forecast_field import MetricArrivalField
from app.engines.forecast_spatial import MetricDomain
from app.engines.road_clock import (
    InvalidRoadClockInputs, RoadClockParameters, _edge_exposure, classify_contact, plan,
)
from app.engines.road_exposure import Contact, ContactSolver, buffered_exposure, covers_geographic_tube
from app.geodata.models import Observation, Polygon as GeographicPolygon
from app.scenarios import load_demo


REFERENCE = datetime(2026, 1, 1, tzinfo=UTC)
M0 = SpreadRates(1, 1, 1)
M1 = SpreadRates(4, 1, 2)


def metric_field(seeds=Point(0, 0), rates=M0, horizon=100, heading=(1.0, 0.0)):
    return MetricArrivalField(seeds, box(-200, -200, 200, 200), horizon, rates, heading)


def bracket(field, line, radius=0):
    return ContactSolver(field, 0.001).bounds(buffered_exposure(LineString(line), radius))


def assert_bracket(contact, expected, width):
    assert contact.lower_s <= expected <= contact.upper_s
    assert contact.upper_s - contact.lower_s <= width


def test_rc01_rc03_isotropic_interior_minimum_of_full_polyline():
    road = [(20, -30), (20, 30), (60, 45)]
    contact = bracket(metric_field(), road)
    assert_bracket(contact, 20, 1e-6)
    assert all(Point(0, 0).distance(Point(*end)) > 20 for end in (road[0], road[-1]))


def test_rc02_buffer_envelopes_include_real_rounded_geometry():
    line = LineString([(20, -25), (20, 25), (40, 40)])
    exposure = buffered_exposure(line, 5)
    dense_circle_approximation = line.buffer(5, quad_segs=256)
    assert exposure.outer.covers(dense_circle_approximation)
    # The reference buffer also uses inscribed arcs. Check inner vertices against the true metric tube.
    assert all(line.distance(Point(position)) <= 5 for position in get_coordinates(exposure.inner))
    assert_bracket(ContactSolver(metric_field(), 0.001).bounds(exposure), 15, 0.025)


@pytest.mark.parametrize(("x", "expected"), [(40, 10), (-14, 14)], ids=["RC04-head", "RC05-backing"])
def test_anisotropic_head_and_backing_continuous_segment_contact(x, expected):
    assert_bracket(bracket(metric_field(rates=M1), [(x, -40), (x, 40)]), expected, 0.0021)


def test_rc06_rc21_oblique_contact_matches_independent_infinite_line_support():
    heading = (cos(radians(31)), sin(radians(31)))
    normal = (cos(radians(69)), sin(radians(69)))
    tangent = (-normal[1], normal[0])
    center = tuple(40 * component for component in normal)
    line = [tuple(value + k * direction for value, direction in zip(center, tangent)) for k in (-65, 65)]
    n_parallel = cos(radians(38))
    n_transverse = sin(radians(38))
    support = 1.5 * n_parallel + ((2.5 * n_parallel)**2 + (2 * n_transverse)**2)**0.5
    # Half-space supporting the circular tube. The long segment contains the supporting contact.
    assert_bracket(bracket(metric_field(rates=M1, heading=heading), line, radius=4), 36 / support, 0.02)


def test_rc07_rc08_multiple_seeds_and_polygon_hole():
    line = [(20, -1), (20, 1)]
    assert_bracket(bracket(metric_field(MultiPoint([(0, 0), (16, 0)])), line), 4, 1e-6)
    hole = Polygon(
        [(-20, -20), (20, -20), (20, 20), (-20, 20)],
        [[(-10, -10), (10, -10), (10, 10), (-10, 10)]],
    )
    assert_bracket(bracket(metric_field(hole, M1), [(0, -1), (0, 1)]), 2.5, 0.0021)
    assert_bracket(bracket(metric_field(hole), [(0, -1), (0, 1)]), 9, 1e-6)


@pytest.fixture
def domain():
    return MetricDomain("EPSG:32635", (26.98, 48.98, 27.02, 49.02))


def evaluate(domain, field, line, radius=0, source_bounds=(26.9, 48.9, 27.1, 49.1), burned=GeometryCollection(), guard=True):
    return _edge_exposure(
        "edge", line, ContactSolver(field, 0.001), domain, source_bounds, guard, burned, REFERENCE, radius,
    )


def test_rc09_rc10_confirmed_zero_intersection_and_tangency_even_with_partial_coverage(domain):
    x, y = domain.forward.transform(27, 49)
    seed = box(x - 10, y - 10, x + 10, y + 10)
    coverage = box(x - 30, y - 30, x + 30, y + 30)
    field = MetricArrivalField(seed, coverage, 100, M0, (1.0, 0.0))
    for height in (y, y + 10):
        edge = evaluate(domain, field, LineString([(x - 45, height), (x + 45, height)]))
        assert edge.availability_status == "already_affected"
        assert edge.lower_bound_s == edge.upper_bound_s == edge.seconds_to_hazard == 0


def test_rc11_rc13_inclusive_exact_horizon_and_ambiguous_comparison():
    edge = classify_contact("edge", Contact(10, 10), REFERENCE, 10)
    assert edge.availability_status == "predicted_affected" and edge.seconds_to_hazard == 10
    for rates, distance in ((M0, 10), (M1, 40)):
        contact = bracket(metric_field(rates=rates, horizon=10), [(distance, -5), (distance, 5)])
        assert contact.lower_s <= 10
        unknown = classify_contact("edge", contact, REFERENCE, 10)
        assert unknown.availability_status == "unknown" and unknown.reason == "horizon_uncertain"


@pytest.mark.parametrize(("rates", "x"), [(M0, 11), (M1, 41)])
def test_rc12_contact_after_horizon_keeps_public_arrivals_null(rates, x):
    contact = bracket(metric_field(rates=rates, horizon=10), [(x, -5), (x, 5)])
    edge = classify_contact("edge", contact, REFERENCE, 10)
    assert edge.availability_status == "not_affected_within_horizon"
    assert edge.hazard_arrival_time is edge.seconds_to_hazard is None


def test_rc14_full_tube_must_not_cross_an_interior_coverage_hole(domain):
    x, y = domain.forward.transform(27, 49)
    coverage = domain.coverage.difference(box(x - 2, y - 6, x + 2, y - 2))
    field = MetricArrivalField(Point(x - 30, y), coverage, 100, M0, (1.0, 0.0))
    line = LineString([(x - 10, y), (x + 10, y)])
    assert coverage.covers(line)
    edge = evaluate(domain, field, line, radius=7)
    assert edge.availability_status == "unknown" and edge.reason == "forecast_coverage_incomplete"


def test_rc15_geographic_guard_and_road_source_are_independent(domain):
    x, y = domain.forward.transform(26.98005, 49)
    line = LineString([(x, y - 15), (x, y + 15)])
    field = MetricArrivalField(Point(x + 100, y), domain.coverage.buffer(100), 100, M0, (1.0, 0.0))
    assert field.coverage.covers(buffered_exposure(line, 15).outer)
    assert not covers_geographic_tube(domain, line, 15, domain.bounds)
    assert evaluate(domain, field, line, radius=15).reason == "forecast_coverage_incomplete"

    x, y = domain.forward.transform(27, 49)
    central = LineString([(x, y - 10), (x, y + 10)])
    assert evaluate(domain, field, central, radius=15, source_bounds=(26.99, 48.99, 27.00003, 49.01)).reason == (
        "road_source_coverage_incomplete"
    )
    assert evaluate(domain, field, central, radius=15, guard=False).reason == "forecast_coverage_incomplete"


def test_rc16_constituent_burned_area_is_restricted_without_spreading_from_it(domain):
    x, y = domain.forward.transform(27, 49)
    field = MetricArrivalField(Point(x - 300, y), domain.coverage, 100, M0, (1.0, 0.0))
    line = LineString([(x, y - 10), (x, y + 10)])
    burned = box(x + 9, y - 2, x + 11, y + 2)
    assert not burned.intersects(line)
    edge = evaluate(domain, field, line, radius=15, burned=burned)
    assert edge.availability_status == "unknown"
    assert edge.reason == "burned_area_restriction" and edge.burned_area_restricted
    assert edge.lower_bound_s is edge.upper_bound_s is None


def test_rc17_rc18_fractional_floor_and_unrepresentable_subsecond():
    edge = classify_contact("edge", Contact(5.87, 5.91), REFERENCE, 100)
    assert edge.lower_bound_s == 5.87 and edge.upper_bound_s == 5.91
    assert edge.seconds_to_hazard == 5 and edge.hazard_arrival_time == REFERENCE + timedelta(seconds=5)
    subsecond = classify_contact("edge", Contact(0.7, 0.8), REFERENCE, 100)
    assert subsecond.availability_status == "unknown" and subsecond.reason == "subsecond_unrepresentable"
    assert subsecond.seconds_to_hazard is None


def test_rc19_reverse_edges_preserve_identical_exposure_and_directional_graph():
    inputs = load_demo().inputs
    config = ForecastConfig(inputs.forecast_reference_time, 1800, 900)
    detected = detect(inputs, inputs.observations[0], config.reference_time)
    modeled = forecast(detected, inputs, config)
    graph = inputs.road_network
    before = graph.model_dump()
    result = plan(modeled, graph, (), config)
    by_id = {edge.edge_id: edge for edge in result.road_clock}
    by_coordinates = {edge.coordinates: edge for edge in graph.edges}
    checked = 0
    for edge in graph.edges:
        reverse = by_coordinates.get(edge.coordinates[::-1])
        if reverse is not None:
            assert replace(by_id[edge.edge_id], edge_id=reverse.edge_id) == by_id[reverse.edge_id]
            checked += 1
    assert checked > 0
    assert tuple(edge.edge_id for edge in result.road_clock) == tuple(edge.edge_id for edge in graph.edges)
    assert graph.model_dump() == before


def test_rc16_burned_source_remains_traceable_and_initialization_is_experimental():
    inputs = load_demo().inputs
    config = ForecastConfig(inputs.forecast_reference_time, 1800, 900)
    detected = detect(inputs, inputs.observations[0], config.reference_time)
    modeled = forecast(detected, inputs, config)
    polygon = GeographicPolygon(type="Polygon", coordinates=((
        (24.008, 49.009), (24.013, 49.009), (24.013, 49.014), (24.008, 49.014), (24.008, 49.009),
    ),))
    observation = Observation(
        observation_id="burned_fixture", source_id="burned_source", observation_type="burned_area",
        provenance="observed", observed_at=config.reference_time, received_at=config.reference_time, geometry=polygon,
    )
    with_burned = replace(modeled, road_evidence=RoadExposureEvidence(modeled.road_evidence.road_source, (observation,)))
    result = plan(with_burned, inputs.road_network, (), config)
    assert any(edge.burned_area_restricted for edge in result.road_clock)
    assert "burned_source" in result.road_clock_metadata.source_ids
    assert result.road_clock_metadata.initialization.kind == "synthetic_demonstration"
    assert not result.road_clock_metadata.initialization.eligible_for_operational_decisions


@pytest.mark.parametrize(("radius", "tolerance"), [(-1, 0.001), (float("nan"), 0.001), (30, 0), (30, float("inf"))])
def test_rc20_invalid_parameters_are_typed(radius, tolerance):
    with pytest.raises(InvalidRoadClockInputs):
        RoadClockParameters(radius, tolerance)
