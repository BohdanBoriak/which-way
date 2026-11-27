"""Independent metric and geospatial reference cases for WW-02.2."""

from math import cos, radians, sin

import numpy as np
import pytest
from pyproj import Proj
from shapely.geometry import MultiPoint, MultiPolygon, Point, Polygon, box

from app.engines.contracts import ModeledArrival, SpreadRates
from app.engines.forecast_field import InvalidSpreadParameters, MetricArrivalField
from app.engines.forecast_spatial import InvalidForecastProjection, MetricDomain


def field(seeds=Point(0, 0), rates=SpreadRates(2, 2, 2), heading=(1.0, 0.0), horizon=500):
    return MetricArrivalField(seeds, box(-200, -200, 200, 200), horizon, rates, heading)


@pytest.mark.parametrize(("x", "y", "seconds"), [
    (0, 0, 0), (6, 8, 5), (-6, 8, 5), (0, -10, 5),
], ids=["F01", "F02", "F03-opposite", "F03-axis"])
def test_isotropic_point_closed_form(x, y, seconds):
    assert field().sample(x, y) == ModeledArrival(seconds)


def test_f04_multi_seed_minimum_and_f05_nearest_polygon_edge():
    assert field(MultiPoint([(0, 0), (20, 0)])).sample(18, 0) == ModeledArrival(1)
    seed = box(-6, -6, 6, 6)
    assert field(seed).sample(8, 0) == ModeledArrival(1)
    assert field(seed).sample(0, 0) == ModeledArrival(0)


def test_f06_multiple_components_and_holes_f17_anisotropic_hole():
    seed = Polygon([(-20, -20), (20, -20), (20, 20), (-20, 20)],
                   [[(-10, -10), (10, -10), (10, 10), (-10, 10)]])
    region = MultiPolygon([seed, box(30, 30, 40, 40)])
    assert field(region).sample(0, 0) == ModeledArrival(5)
    assert field(region).sample(35, 35) == ModeledArrival(0)
    assert field(region).sample(10, 0) == ModeledArrival(0)
    assert field(region, SpreadRates(4, 1, 2)).sample(0, 0) == ModeledArrival(2.5)


def test_f07_f08_distinct_head_and_backing_axes():
    solution = field(rates=SpreadRates(4, 1, 2))
    assert solution.sample(40, 0) == ModeledArrival(10)
    assert solution.sample(-10, 0) == ModeledArrival(10)
    assert solution.sample(0, 0) == ModeledArrival(0)


@pytest.mark.parametrize("angle", [0, 23, 90, 153, 180, 237, 311])
def test_f09_ellipse_points_from_parametric_front(angle):
    theta = radians(angle)
    t = 7.25
    solution = field(rates=SpreadRates(4, 1, 2))
    x = (1.5 + 2.5 * cos(theta)) * t
    y = 2 * sin(theta) * t
    assert solution.sample(x, y).offset_s == pytest.approx(t, abs=1e-12)


def test_f10_equal_rates_reduce_to_m0_for_any_heading():
    arguments = ([4, 11, -2], [3, -4, 7])
    expected = np.array([5, (137)**0.5, (53)**0.5]) / 2
    np.testing.assert_allclose(field(heading=(0.6, 0.8)).sample_batch(*arguments), expected, rtol=0, atol=1e-12)


@pytest.mark.parametrize(("wind_from", "heading"), [(0, (0, -1)), (90, (-1, 0)), (180, (0, 1)), (270, (1, 0))])
def test_f12_cardinal_true_wind_at_utm_central_meridian(wind_from, heading):
    domain = MetricDomain("EPSG:32635", (26.99, 48.99, 27.01, 49.01))
    assert domain.wind_heading(wind_from) == pytest.approx(heading, abs=1e-8)


def test_f13_f16_arbitrary_true_heading_uses_grid_convergence():
    domain = MetricDomain("EPSG:32635", (24.08, 48.98, 24.12, 49.02))
    convergence = Proj("EPSG:32635").get_factors(24.10, 49).meridian_convergence
    theta = radians(37 + 180 - convergence)
    heading = domain.wind_heading(37)
    assert heading == pytest.approx((sin(theta), cos(theta)), abs=1e-7)
    assert abs(heading[0] - sin(radians(217))) > 0.01
    solution = field(rates=SpreadRates(5, 1, 3), heading=heading)
    assert solution.sample(heading[0] * 35, heading[1] * 35).offset_s == pytest.approx(7, abs=1e-12)


def test_f14_rationalized_formula_near_degenerate_limit():
    solution = field(rates=SpreadRates(100, 1e-9, 2))
    assert solution.sample(100, 0).offset_s == pytest.approx(1, rel=1e-14)
    assert solution.sample(-25e-9, 0).offset_s == pytest.approx(25, rel=1e-14)
    assert solution.sample(100, 1e-8).offset_s == pytest.approx(1, rel=1e-14)


def test_elliptical_minimum_over_an_edge_interior_includes_drift():
    solution = field(box(-20, -2, 20, 2), SpreadRates(4, 1, 2))
    # To reach y=12 the upper edge needs five seconds. The contact is x=-7.5.
    assert solution.sample(0, 12) == ModeledArrival(5)


def test_anisotropic_polygon_arrival_against_independent_feasibility_bisection():
    seed = Polygon([(-10, -9), (6, -12), (16, 4), (-6, 12)], [[(-2, -2), (1, -2), (1, 2), (-2, 2)]])
    from shapely.affinity import scale

    transformed = scale(seed, xfact=1 / 2.5, yfact=1 / 2, origin=(0, 0))
    solution = field(seed, SpreadRates(4, 1, 2))
    for x, y in ((-16, 1), (4, 19), (17, 7), (0, 0), (2, 3)):
        low, high = 0.0, 100.0
        for _ in range(55):
            time = (low + high) / 2
            shifted = Point((x - 1.5 * time) / 2.5, y / 2)
            if transformed.distance(shifted) <= time:
                high = time
            else:
                low = time
        assert solution.sample(x, y).offset_s == pytest.approx(high, abs=1e-10)


def test_f15_projection_axis_order_round_trip_and_zone_validation():
    domain = MetricDomain("EPSG:32635", (26.99, 48.99, 27.01, 49.01))
    east, north = domain.forward.transform(27, 49)
    assert east == pytest.approx(500_000, abs=1e-6)
    assert 5_400_000 < north < 5_500_000
    assert domain.inverse.transform(east, north) == pytest.approx((27, 49), abs=1e-10)
    for crs in ("EPSG:32636", "EPSG:32735", "EPSG:4326", "unknown"):
        with pytest.raises(InvalidForecastProjection):
            MetricDomain(crs, domain.bounds)


def test_f18_f19_f20_boundary_beyond_horizon_and_missing_are_distinct():
    solution = field(horizon=20)
    assert solution.sample(40, 0) == ModeledArrival(20)
    assert solution.sample(41, 0) == "no_arrival_within_horizon"
    assert solution.sample(200, 0) == "no_arrival_within_horizon"
    assert solution.sample(200.1, 0) == "insufficient_data"
    assert solution.sample(float("nan"), 0) == "insufficient_data"
    assert solution.sample(float("inf"), 0) == "insufficient_data"
    assert float(solution.arrival_seconds(2.0, 0.0)) == 1
    np.testing.assert_equal(solution.sample_batch([40, 41, 200.1], 0), [20, np.inf, np.nan])


@pytest.mark.parametrize("rates", [
    SpreadRates(1, 2, 1), SpreadRates(0, 0, 1), SpreadRates(1, -1, 1),
    SpreadRates(float("nan"), 1, 1), SpreadRates(2, 1, float("inf")), SpreadRates(1, 1e-12, 1),
])
def test_f23_f24_invalid_rates_raise_typed_error(rates):
    with pytest.raises(InvalidSpreadParameters):
        field(rates=rates)
