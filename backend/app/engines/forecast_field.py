"""Continuous homogeneous arrival times in the projected metric plane."""

from collections.abc import Callable, Iterator
from math import hypot, isfinite, sqrt

import numpy as np
from numpy.typing import ArrayLike, NDArray
from shapely import distance, get_coordinates, intersects_xy, points
from shapely.geometry.base import BaseGeometry

from app.engines.contracts import Arrival, ForecastError, ModeledArrival, SpreadRates


class InvalidSpreadParameters(ForecastError):
    code = "invalid_spread_parameters"
    public_message = "The forecast spread-rate configuration is invalid."


def validate_rates(rates: SpreadRates) -> None:
    values = (rates.head_m_s, rates.back_m_s, rates.transverse_m_s)
    if any(type(rate) not in (int, float) or not isfinite(rate) or not 1e-9 <= rate <= 1e3 for rate in values):
        raise InvalidSpreadParameters("Rates must be finite and between 1e-9 and 1e3 metres per second.")
    if rates.head_m_s < rates.back_m_s:
        raise InvalidSpreadParameters("The head rate must be at least the backing rate.")


def _rings(geometry: BaseGeometry) -> Iterator[NDArray[np.float64]]:
    if geometry.geom_type == "Polygon":
        yield get_coordinates(geometry.exterior)
        for interior in geometry.interiors:
            yield get_coordinates(interior)
    elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in geometry.geoms:
            yield from _rings(part)


class MetricArrivalField:
    """Evaluate the exact homogeneous field within a fixed projected footprint."""

    def __init__(
        self, seeds: BaseGeometry, coverage: BaseGeometry, horizon_s: int,
        rates: SpreadRates, heading: tuple[float, float],
        geographic_mask: Callable[[NDArray[np.float64], NDArray[np.float64]], NDArray[np.bool_]] | None = None,
    ) -> None:
        validate_rates(rates)
        if not np.isfinite(heading).all() or not np.isclose(hypot(*heading), 1, rtol=0, atol=1e-12):
            raise InvalidSpreadParameters("The projected heading must be a unit vector.")
        self.seeds = seeds
        self.coverage = coverage
        self.horizon_s = horizon_s
        self.rates = rates
        self.heading = heading
        self._geographic_mask = geographic_mask
        self._isotropic = rates.head_m_s == rates.back_m_s == rates.transverse_m_s
        self._a = (rates.head_m_s + rates.back_m_s) / 2
        self._b = rates.transverse_m_s
        self._c = (rates.head_m_s - rates.back_m_s) / 2
        self._a_coefficient = (rates.head_m_s / self._a) * (rates.back_m_s / self._a)
        self._vertices = np.unique(get_coordinates(seeds), axis=0)
        self._segments = tuple(
            self._segment(start, end)
            for ring in _rings(seeds) for start, end in zip(ring, ring[1:])
            if not np.array_equal(start, end)
        ) if not self._isotropic else ()

    @property
    def time_lipschitz_s_per_m(self) -> float:
        """Upper bound on time variation per metre in the continuous model."""
        return self._a / (min(self._a, self._b) * self.rates.back_m_s)

    @property
    def work_per_sample(self) -> int:
        return len(self._vertices) + len(self._segments)

    def _segment(self, start: NDArray[np.float64], end: NDArray[np.float64]) -> tuple:
        dx, dy = end - start
        length = hypot(dx, dy)
        tangent = (dx / length, dy / length)
        normal = (-tangent[1], tangent[0])
        return (*start, length, tangent, normal, self._support(*normal), self._support(-normal[0], -normal[1]))

    def _support(self, nx: float, ny: float) -> tuple[float, float, float]:
        hx, hy = self.heading
        parallel = nx * hx + ny * hy
        transverse = -nx * hy + ny * hx
        d = hypot(self._a * parallel, self._b * transverse)
        u, v = self._a * parallel / d, self._b * transverse / d
        if parallel < 0:
            # Rationalized support and contact abscissa retain precision near the backing axis.
            support = (
                self.rates.head_m_s * self.rates.back_m_s * parallel**2 + (self._b * transverse)**2
            ) / (d - self._c * parallel)
            x = self._a * v**2 / (1 - u) - self.rates.back_m_s
        else:
            support = d + self._c * parallel
            x = self._c + self._a * u
        y = self._b * v
        return support, hx * x - hy * y, hy * x + hx * y

    def _point_time(self, dx: NDArray[np.float64], dy: NDArray[np.float64]) -> NDArray[np.float64]:
        hx, hy = self.heading
        parallel = hx * dx + hy * dy
        p = parallel / self._a
        q = (-hy * dx + hx * dy) / self._b
        length = np.hypot(p, q)
        b_term = (self._c / self._a) * p
        root = np.hypot(b_term, sqrt(self._a_coefficient) * length)
        positive = b_term >= 0
        rationalized = np.divide(length**2, root + b_term, out=np.zeros_like(root), where=positive & (length > 0))
        result = np.where(positive, rationalized, (root - b_term) / self._a_coefficient)
        axial = np.where(parallel < 0, -parallel / self.rates.back_m_s, parallel / self.rates.head_m_s)
        return np.where(q == 0, axial, result)

    def _continuous(self, x: NDArray[np.float64], y: NDArray[np.float64]) -> NDArray[np.float64]:
        if self._isotropic:
            return distance(self.seeds, points(x, y)) / self.rates.head_m_s
        earliest = np.full(x.shape, np.inf)
        for sx, sy in self._vertices:
            np.minimum(earliest, self._point_time(x - sx, y - sy), out=earliest)
        for sx, sy, length, (tx, ty), (nx, ny), outward, inward in self._segments:
            dx, dy = x - sx, y - sy
            toward = dx * nx + dy * ny
            projection = dx * tx + dy * ty
            for sign, (support, vx, vy) in ((1, outward), (-1, inward)):
                time = sign * toward / support
                contact = projection - time * (vx * tx + vy * ty)
                on_segment = (time >= 0) & (contact >= 0) & (contact <= length)
                np.minimum(earliest, time, out=earliest, where=on_segment)
        return np.where(intersects_xy(self.seeds, x, y), 0.0, earliest)

    def arrival_seconds(self, x_m: ArrayLike, y_m: ArrayLike) -> NDArray[np.float64]:
        """Uncensored times for covered points and NaN for unknown coordinates."""
        x, y = np.broadcast_arrays(np.asarray(x_m, dtype=float), np.asarray(y_m, dtype=float))
        covered = np.asarray(np.isfinite(x) & np.isfinite(y)).copy()
        covered[covered] = intersects_xy(self.coverage, x[covered], y[covered])
        if self._geographic_mask is not None:
            covered[covered] = self._geographic_mask(x[covered], y[covered])
        result = np.full(x.shape, np.nan)
        result[covered] = self._continuous(x[covered], y[covered])
        return result

    def sample_batch(self, x_m: ArrayLike, y_m: ArrayLike) -> NDArray[np.float64]:
        """Seconds for finite arrivals, positive infinity beyond the horizon, and NaN for unknown."""
        result = self.arrival_seconds(x_m, y_m)
        return np.where(result > self.horizon_s, np.inf, result)

    def sample(self, x_m: float, y_m: float) -> Arrival:
        seconds = float(self.sample_batch([x_m], [y_m])[0])
        if np.isnan(seconds):
            return "insufficient_data"
        if np.isinf(seconds):
            return "no_arrival_within_horizon"
        return ModeledArrival(seconds)
