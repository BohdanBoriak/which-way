from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.engines.contracts import ObservationTiming, SourceCoverage
from app.engines.detection import (
    InsufficientSpreadSeeds, InvalidDetectionInputs, InvalidDetectionTime, InvalidInitialObservation,
    InvalidObservationGeometry, ObservationAvailabilityError, ObservationCoverageError, ObservationProvenanceError,
    detect,
)
from app.geodata.models import HazardInputs, MultiPolygon, Observation, Point, Polygon, SourceMetadata


REFERENCE = datetime(2024, 2, 3, 12, tzinfo=UTC)
ACQUIRED = datetime(2024, 2, 3, 11, 45, tzinfo=UTC)
RECEIVED = datetime(2024, 2, 3, 11, 49, 30, 500000, tzinfo=UTC)
BOUNDS = (20.0, 40.0, 22.0, 42.0)
OUTER = ((20.5, 40.5), (21.5, 40.5), (21.5, 41.5), (20.5, 41.5), (20.5, 40.5))
HOLE = ((20.7, 40.7), (20.7, 41.0), (21.0, 41.0), (21.0, 40.7), (20.7, 40.7))
OTHER_POLYGON = ((20.1, 40.1), (20.4, 40.1), (20.4, 40.4), (20.1, 40.4), (20.1, 40.1))


def point(lon=20.25, lat=40.35):
    return Point(type="Point", coordinates=(lon, lat))


def polygon():
    return Polygon(type="Polygon", coordinates=(OUTER, HOLE))


def observation(identifier="fire_a", *, kind="active_fire", geometry=None, source_id="source_a", observed_at=ACQUIRED):
    return Observation(
        observation_id=identifier, source_id=source_id, observation_type=kind,
        provenance="synthetic" if kind == "synthetic_ignition" else "observed",
        geometry=geometry if geometry is not None else polygon() if kind == "burned_area" else point(),
        observed_at=observed_at, received_at=RECEIVED,
    )


def source(identifier="source_a", *, synthetic=False, coverage=BOUNDS, limitations=()):
    return SourceMetadata(
        source_id=identifier, name="Test-only evidence", dataset_reference="offline_detection_fixture",
        provenance="synthetic" if synthetic else "observed", coverage=coverage, attribution="Test fixture",
        observed_at=ACQUIRED, available_at=REFERENCE - timedelta(minutes=12),
        availability_evidence=None if synthetic else "Test-only dissemination record",
        limitations=limitations,
    )


def snapshot(*observations, sources=None, scenario_type="historical"):
    return HazardInputs.model_validate({
        "scenario_id": "test_detection", "scenario_type": scenario_type, "bounds": BOUNDS,
        "metric_crs": "EPSG:32634", "forecast_reference_time": REFERENCE,
        "observations": observations,
        "sources": sources if sources is not None else (source(synthetic=scenario_type == "synthetic"),),
        "wind": {"source_id": "source_a", "valid_at": REFERENCE, "wind_speed_m_s": 2, "wind_from_deg": 160},
        "road_network": {
            "source_id": "source_a",
            "nodes": [{"node_id": "a", "position": (20.2, 40.2)}, {"node_id": "b", "position": (20.3, 40.3)}],
            "edges": [{
                "edge_id": "a_b", "from_node_id": "a", "to_node_id": "b",
                "coordinates": [(20.2, 40.2), (20.3, 40.3)], "speed_basis": "synthetic",
                "length_m": 100, "speed_m_s": 10, "travel_time_s": 10,
            }],
        },
    })


def test_d01_synthetic_ignition_is_the_unbuffered_point():
    ignition = observation(kind="synthetic_ignition")
    result = detect(snapshot(ignition, scenario_type="synthetic"), ignition, REFERENCE)
    assert result.provenance == "synthetic"
    assert result.seed_observation_ids == ("fire_a",)
    assert result.initial_hazard == result.spread_seeds == (Point(type="Point", coordinates=(20.25, 40.35)),)
    assert result.burned_observations == result.thermal_anomalies == ()


def test_d03_same_product_and_acquisition_can_seed_several_geometries():
    a = observation()
    b = observation("fire_b", geometry=point(21.6, 41.7))
    result = detect(snapshot(b, a), b, REFERENCE)
    assert result.seed_observation_ids == ("fire_a", "fire_b")
    assert result.spread_seeds == (point(20.25, 40.35), point(21.6, 41.7))
    assert result.initial_hazard == result.spread_seeds
    assert result.provenance == "observed"


def test_d04_burned_polygons_are_separate_even_when_they_contain_the_seed():
    a = observation(geometry=point(21.25, 41.25))
    burned = observation("burned", kind="burned_area")
    result = detect(snapshot(burned, a), a, REFERENCE)
    assert result.spread_seeds == (point(21.25, 41.25),)
    assert result.burned_observations == (burned,)
    assert result.burned_observations[0].geometry.coordinates == (OUTER, HOLE)
    assert any("road-access conditions require separate evidence" in text for text in result.limitations)


@pytest.mark.parametrize("kind", ["burned_area", "thermal_anomaly"], ids=["D05", "D06"])
def test_non_seed_selection_signals_insufficient_data(kind):
    item = observation(kind=kind)
    with pytest.raises(InsufficientSpreadSeeds) as error:
        detect(snapshot(item), item, REFERENCE)
    assert error.value.code == "insufficient_spread_seeds"


def test_d07_thermal_anomaly_is_retained_without_promoting_it_to_active_fire():
    active = observation()
    thermal = observation("heat", kind="thermal_anomaly", geometry=point(21.6, 41.7))
    inputs = snapshot(active, thermal)
    result = detect(inputs, active, REFERENCE)
    assert result.thermal_anomalies == (thermal,)
    assert result.seed_observation_ids == ("fire_a",)
    assert result.spread_seeds == (point(20.25, 40.35),)
    with pytest.raises(InsufficientSpreadSeeds):
        detect(inputs, thermal, REFERENCE)


@pytest.mark.parametrize("received", [REFERENCE + timedelta(microseconds=1), None], ids=["D08", "D09"])
def test_ineligible_group_member_cannot_bypass_direct_call_validation(received):
    active = observation()
    invalid = observation("fire_b").model_copy(update={"received_at": received})
    inputs = snapshot(active).model_copy(update={"observations": (active, invalid)})
    with pytest.raises(ObservationAvailabilityError):
        detect(inputs, active, REFERENCE)


@pytest.mark.parametrize("evidence", [None, "", "   "])
def test_d10_historical_source_requires_documented_availability(evidence):
    active = observation()
    invalid = source().model_copy(update={"availability_evidence": evidence})
    inputs = snapshot(active).model_copy(update={"sources": (invalid,)})
    with pytest.raises(ObservationAvailabilityError):
        detect(inputs, active, REFERENCE)


def test_source_availability_must_not_follow_the_observations_availability():
    active = observation()
    invalid = source().model_copy(update={"available_at": RECEIVED + timedelta(seconds=1)})
    with pytest.raises(ObservationAvailabilityError):
        detect(snapshot(active).model_copy(update={"sources": (invalid,)}), active, REFERENCE)


def test_d11_distinct_acquisitions_stay_separate():
    a = observation()
    b = observation("later_fire", observed_at=ACQUIRED + timedelta(seconds=1), geometry=point(21.7, 41.8))
    result = detect(snapshot(a, b), a, REFERENCE)
    assert result.seed_observation_ids == ("fire_a",)
    assert result.spread_seeds == (point(20.25, 40.35),)
    assert tuple(item.observation_id for item in result.observation_timings) == ("fire_a", "later_fire")


def test_d12_matching_acquisitions_from_different_products_stay_separate():
    a = observation()
    b = observation("other_source", source_id="source_b", geometry=point(21.7, 41.8))
    result = detect(snapshot(a, b, sources=(source(), source("source_b"))), a, REFERENCE)
    assert result.seed_observation_ids == ("fire_a",)
    assert result.source_ids == ("source_a",)
    assert result.spread_seeds == (point(20.25, 40.35),)


@pytest.mark.parametrize("coordinates", [(22.1, 40.35), (40.35, 20.25)])
def test_d13_geometry_must_be_inside_scenario_in_longitude_latitude_order(coordinates):
    active = observation()
    outside = observation(geometry=point(*coordinates))
    inputs = snapshot(active).model_copy(update={"observations": (outside,)})
    with pytest.raises(ObservationCoverageError, match="scenario bounds"):
        detect(inputs, outside, REFERENCE)


def test_d14_every_vertex_must_be_in_the_declared_source_coverage():
    active = observation(geometry=polygon())
    narrow = source(coverage=(20.0, 40.0, 21.25, 42.0))
    with pytest.raises(ObservationCoverageError, match="source bounds"):
        detect(snapshot(active, sources=(narrow,)), active, REFERENCE)


@pytest.mark.parametrize(("kind", "geometry"), [
    ("active_fire", Polygon(type="Polygon", coordinates=(((20.5, 40.5), (21.5, 41.5), (20.5, 41.5),
                                                           (21.5, 40.5), (20.5, 40.5)),))),
    ("active_fire", MultiPolygon(type="MultiPolygon", coordinates=((OUTER,), (OUTER,)))),
    ("burned_area", Polygon(type="Polygon", coordinates=(OUTER, OTHER_POLYGON))),
    ("active_fire", polygon().model_copy(update={"coordinates": (OUTER[:-1],)})),
    ("active_fire", point().model_copy(update={"coordinates": (float("nan"), 40.35)})),
    ("active_fire", point().model_copy(update={"coordinates": (float("inf"), 40.35)})),
    ("thermal_anomaly", polygon()),
    ("burned_area", point()),
], ids=["self-intersection", "overlap", "outside-hole", "open-ring", "NaN", "infinity", "thermal-polygon", "burned-point"])
def test_d15_invalid_geometry_is_rejected_without_repair(kind, geometry):
    valid = observation()
    invalid = observation(kind=kind, geometry=geometry)
    inputs = snapshot(valid).model_copy(update={"observations": (invalid,)})
    with pytest.raises(InvalidObservationGeometry):
        detect(inputs, invalid, REFERENCE)


def test_d16_observation_provenance_must_match_the_type_and_source():
    active = observation()
    wrong_source = source().model_copy(update={"provenance": "modeled"})
    inputs = snapshot(active)
    with pytest.raises(ObservationProvenanceError):
        detect(inputs.model_copy(update={"sources": (wrong_source,)}), active, REFERENCE)
    mislabeled = active.model_copy(update={"provenance": "synthetic"})
    with pytest.raises(ObservationProvenanceError):
        detect(inputs.model_copy(update={"observations": (mislabeled,)}), mislabeled, REFERENCE)


def test_synthetic_observations_cannot_initialize_a_historical_forecast():
    ignition = observation(kind="synthetic_ignition")
    inputs = snapshot(ignition, scenario_type="synthetic").model_copy(update={"scenario_type": "historical"})
    with pytest.raises(ObservationProvenanceError):
        detect(inputs, ignition, REFERENCE)


@pytest.mark.parametrize("reference", [
    REFERENCE + timedelta(seconds=1), REFERENCE.replace(tzinfo=None),
    REFERENCE.astimezone(timezone(timedelta(hours=1))),
])
def test_d17_reference_must_be_utc_and_match_the_snapshot(reference):
    active = observation()
    with pytest.raises(InvalidDetectionTime):
        detect(snapshot(active), active, reference)


def test_d18_input_objects_are_unchanged_and_result_geometry_is_independent():
    active = observation()
    burned = observation("burned", kind="burned_area")
    inputs = snapshot(active, burned)
    baseline = inputs.model_dump()
    result = detect(inputs, active, REFERENCE)
    result.spread_seeds[0].coordinates = (21.0, 41.0)
    result.burned_observations[0].geometry.coordinates = (OUTER,)
    assert inputs.model_dump() == baseline
    assert active.geometry.coordinates == (20.25, 40.35)


def test_d19_ordering_and_repeat_runs_do_not_change_any_result_field():
    a = observation()
    b = observation("fire_b", geometry=point(21.7, 41.8))
    burned = observation("burned", kind="burned_area", source_id="source_b")
    sources = (source(), source("source_b"))
    initial = snapshot(b, a, burned, sources=sources)
    reordered = snapshot(burned, a, b, sources=tuple(reversed(sources)))
    result = detect(initial, b, REFERENCE)
    assert result == detect(initial, b, REFERENCE) == detect(reordered, b, REFERENCE)
    assert result.seed_observation_ids == ("fire_a", "fire_b")


def test_d20_elapsed_times_use_acquisition_availability_and_reference_separately():
    active = observation()
    result = detect(snapshot(active), active, REFERENCE)
    assert result.observation_timings == (
        ObservationTiming("fire_a", "source_a", ACQUIRED, RECEIVED, 900.0, 270.5, 629.5),
    )
    assert any("fire evolution between those times remain unresolved" in text for text in result.limitations)


def test_d21_source_limitations_and_coverage_preserve_attribution():
    active = observation()
    thermal = observation("heat", kind="thermal_anomaly", source_id="source_b")
    regional = (20.0, 40.0, 21.0, 41.0)
    a = source(limitations=("Cloud obscures the east.",), coverage=regional)
    b = source("source_b", limitations=("Heat source was not corroborated.",))
    result = detect(snapshot(active, thermal, sources=(a, b)), active, REFERENCE)
    assert result.bounds == BOUNDS
    assert result.source_coverages == (SourceCoverage("source_a", regional), SourceCoverage("source_b", BOUNDS))
    assert "[source_a] Cloud obscures the east." in result.limitations
    assert "[source_b] Heat source was not corroborated." in result.limitations


def test_d22_polygon_parts_and_holes_are_preserved_without_dilation():
    geometry = MultiPolygon(type="MultiPolygon", coordinates=((OUTER, HOLE), (OTHER_POLYGON,)))
    active = observation(geometry=geometry)
    result = detect(snapshot(active), active, REFERENCE)
    assert len(result.spread_seeds) == 1
    seed = result.spread_seeds[0]
    assert seed.type == "MultiPolygon"
    assert seed.coordinates == ((OUTER, HOLE), (OTHER_POLYGON,))


def test_nonmember_initial_and_duplicate_or_unknown_ids_are_rejected():
    active = observation()
    inputs = snapshot(active)
    with pytest.raises(InvalidInitialObservation):
        detect(inputs, observation("unrelated"), REFERENCE)
    with pytest.raises(InvalidDetectionInputs, match="unique"):
        detect(inputs.model_copy(update={"observations": (active, active)}), active, REFERENCE)
    with pytest.raises(InvalidDetectionInputs, match="unique"):
        detect(inputs.model_copy(update={"sources": (source(), source())}), active, REFERENCE)
    with pytest.raises(InvalidDetectionInputs, match="unknown source"):
        detect(inputs.model_copy(update={"sources": (source("other"),)}), active, REFERENCE)
