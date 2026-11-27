"""Metric buffer envelopes and continuous first-contact bounds for Road Clock."""

from collections.abc import Callable
from dataclasses import dataclass
from math import cos, degrees, isfinite, pi
from sys import float_info

import numpy as np
from shapely import convex_hull, get_coordinates, multipoints, segmentize, union_all
from shapely.affinity import affine_transform, translate
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from app.engines.forecast_field import MetricArrivalField
from app.engines.forecast_spatial import MetricDomain
from app.geodata.models import Bounds


CIRCLE_SIDES = 32
BUFFER_PAD_M = 1e-7
GEO_CERT_SPACING_M = 50.0
GEO_CERT_MAX_POINTS = 16_384
MAX_BISECTIONS = 48
# Lower than the WGS84 curvature radii and UTM's central scale combined.
METRIC_RADIUS_FLOOR_M = 6_290_000
ANGULAR_PAD_DEG = 1e-9


@dataclass(frozen=True)
class Exposure:
    inner: BaseGeometry
    outer: BaseGeometry
    outer_radius_m: float


@dataclass(frozen=True)
class Contact:
    lower_s: float | None
    upper_s: float | None
    after_horizon: bool = False


def buffered_exposure(line: LineString, radius: float) -> Exposure:
    if radius == 0:
        return Exposure(line, line, 0.0)
    xy = get_coordinates(line)
    angles = np.arange(CIRCLE_SIDES) * (2 * pi / CIRCLE_SIDES)
    directions = np.column_stack((np.cos(angles), np.sin(angles)))
    outer_radius = (radius + BUFFER_PAD_M) / cos(pi / CIRCLE_SIDES)

    def sweep(at_radius: float) -> BaseGeometry:
        ends = xy[:, None, :] + directions * at_radius
        vertices = np.concatenate((ends[:-1], ends[1:]), axis=1)
        return union_all(convex_hull(multipoints(vertices)))

    inner_radius = max(0.0, radius - BUFFER_PAD_M)
    inner = sweep(inner_radius) if inner_radius else line
    return Exposure(inner, sweep(outer_radius), outer_radius)


def covers_geographic_tube(
    domain: MetricDomain, line: LineString, outer_radius: float, bounds: Bounds,
) -> bool:
    """Prove containment using centreline disks that cover the whole projected tube."""
    if line.length / GEO_CERT_SPACING_M + len(line.coords) > GEO_CERT_MAX_POINTS:
        return False
    xy = get_coordinates(segmentize(line, GEO_CERT_SPACING_M))
    lon, lat = domain.inverse.transform(xy[:, 0], xy[:, 1], errcheck=True)
    reach = outer_radius + GEO_CERT_SPACING_M / 2 + BUFFER_PAD_M
    delta_lat = degrees(reach / METRIC_RADIUS_FLOOR_M) + ANGULAR_PAD_DEG
    polar_limit = np.max(np.abs(lat)) + delta_lat
    west, south, east, north = bounds
    if not np.isfinite(lon).all() or not isfinite(polar_limit) or polar_limit > 85:
        return False
    # Keep the certificate within the local transverse-Mercator branch, away from wrapping.
    zone_west, _, zone_east, _ = domain.forward.target_crs.area_of_use.bounds
    delta_lon = delta_lat / cos(np.deg2rad(polar_limit)) + ANGULAR_PAD_DEG
    return bool(
        np.min(lon) - delta_lon >= max(west, zone_west, -180)
        and np.max(lon) + delta_lon <= min(east, zone_east, 180)
        and np.min(lat) - delta_lat >= south
        and np.max(lat) + delta_lat <= north
    )


def _distance_allowance(*geometries: BaseGeometry) -> float:
    scale = max(1.0, *(abs(coordinate) for geometry in geometries for coordinate in geometry.bounds))
    return max(1e-8, 128 * float_info.epsilon * scale)


def _first_time(
    predicate: Callable[[float], bool], horizon: float, time_tolerance: float,
) -> tuple[float, float] | None:
    if not predicate(horizon):
        return None
    low, high = 0.0, horizon
    for _ in range(MAX_BISECTIONS):
        if high - low <= time_tolerance:
            return low, high
        middle = (low + high) / 2
        if predicate(middle):
            high = middle
        else:
            low = middle
    return (low, high) if high - low <= time_tolerance else None


class ContactSolver:
    """Prepared homogeneous solver shared by all edges of one forecast."""

    def __init__(self, field: MetricArrivalField, time_tolerance: float) -> None:
        self.field = field
        self.time_tolerance = time_tolerance
        rates = field.rates
        self.isotropic = rates.head_m_s == rates.back_m_s == rates.transverse_m_s
        a = (rates.head_m_s + rates.back_m_s) / 2
        b = rates.transverse_m_s
        hx, hy = field.heading
        ox, oy = field.coverage.centroid.coords[0]
        self.origin = (ox, oy)
        self.transform = (hx / a, hy / a, -hy / b, hx / b, 0, 0)
        self.drift = (rates.head_m_s - rates.back_m_s) / (rates.head_m_s + rates.back_m_s)
        self.normalized_seed = None if self.isotropic else self._normalized(field.seeds)

    def _normalized(self, geometry: BaseGeometry) -> BaseGeometry:
        return affine_transform(translate(geometry, -self.origin[0], -self.origin[1]), self.transform)

    def bounds(self, exposure: Exposure) -> Contact:
        horizon = self.field.horizon_s
        if self.isotropic:
            seeds = self.field.seeds
            allowance = _distance_allowance(seeds, exposure.inner, exposure.outer)
            rate = self.field.rates.head_m_s
            lower = max(0.0, (seeds.distance(exposure.outer) - allowance) / rate)
            upper = (seeds.distance(exposure.inner) + allowance) / rate
            if not (isfinite(lower) and isfinite(upper) and lower <= upper):
                return Contact(None, None)
            return Contact(lower, upper)

        outer, inner = self._normalized(exposure.outer), self._normalized(exposure.inner)
        seed = self.normalized_seed
        allowance = _distance_allowance(seed, outer, inner) + 128 * float_info.epsilon * horizon

        def distance_gap(geometry: BaseGeometry, time: float) -> float:
            gap = geometry.distance(translate(seed, xoff=self.drift * time)) - time
            if not isfinite(gap):
                raise ValueError("Nonfinite normalized distance.")
            return gap

        if distance_gap(outer, horizon) > allowance:
            return Contact(float(horizon), None, after_horizon=True)
        lower = _first_time(lambda time: distance_gap(outer, time) <= allowance, horizon, self.time_tolerance)
        upper = _first_time(lambda time: distance_gap(inner, time) < -allowance, horizon, self.time_tolerance)
        if lower is None or (upper is not None and lower[0] > upper[1]):
            return Contact(None, None)
        return Contact(lower[0], upper[1] if upper else None)
