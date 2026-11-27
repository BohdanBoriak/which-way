"""Run with python -m scripts.benchmark_forecast from backend, without network or data files."""

import argparse
import json
import os
import platform
import sys
import tracemalloc
from dataclasses import asdict, dataclass
from math import cos, radians, sin
from pathlib import Path
from time import perf_counter

import numpy as np
import pyproj
import shapely
from shapely.affinity import affine_transform, scale, translate
from shapely.geometry import MultiPoint, Point, Polygon
from shapely.geometry.base import BaseGeometry

from app.engines.contracts import SpreadRates
from app.engines.forecast_field import MetricArrivalField
from app.engines.forecast_spatial import MetricDomain, grid_times, make_grid, selected_cells


SEED = 2202
SAMPLES = 1024
TIME_S = 420
HORIZON_S = 3600
CELL_SIZES_M = (40.0, 80.0, 160.0)
TIME_TOLERANCE_S = 1e-6
BUFFER_QUADRANT_SEGMENTS = 256
BISECTION_STEPS = 64


@dataclass(frozen=True)
class Experiment:
    label: str
    model: str
    bearing: float
    rates: SpreadRates
    seeds: BaseGeometry


def experiments() -> tuple[Experiment, ...]:
    polygon = Polygon(
        [(-230, -160), (140, -180), (220, 10), (80, 210), (-180, 120)],
        [[(-60, -40), (60, -40), (30, 65), (-50, 65)]],
    )
    calm = SpreadRates(1, 1, 1)
    return (
        Experiment("calm_point_m0", "M0", 0, calm, Point(0, 0)),
        Experiment("calm_point_m1", "M1", 0, calm, Point(0, 0)),
        Experiment("east_point_m1", "M1", 90, SpreadRates(2, 0.5, 1), Point(0, 0)),
        Experiment("northwest_multi_point_m1", "M1", 315, SpreadRates(2.5, 0.75, 1.3), MultiPoint([(-240, -130), (240, 130)])),
        Experiment("polygon_with_hole_m0", "M0", 0, calm, polygon),
        Experiment("polygon_with_hole_m1", "M1", 215, SpreadRates(1.8, 0.6, 0.9), polygon),
    )


def arrival_metrics(observed, expected):
    error = np.asarray(observed) - expected
    return {
        "samples": int(error.size),
        "mae_s": float(np.mean(np.abs(error))),
        "rmse_s": float(np.sqrt(np.mean(error**2))),
        "max_absolute_s": float(np.max(np.abs(error))),
        "max_late_s": max(0.0, float(np.max(error))),
        "late_fraction": float(np.mean(error > 0)),
        "late_fraction_above_numerical_tolerance": float(np.mean(error > TIME_TOLERANCE_S)),
    }


def benchmark(experiment: Experiment, domain: MetricDomain, samples: np.ndarray) -> dict:
    east, north = domain.coverage.centroid.coords[0]
    bearing = radians(experiment.bearing)
    hx, hy = sin(bearing), cos(bearing)
    rates = experiment.rates
    a, b = (rates.head_m_s + rates.back_m_s) / 2, rates.transverse_m_s
    c = (rates.head_m_s - rates.back_m_s) / 2
    seeds = experiment.seeds
    aligned = affine_transform(seeds, [hx, hy, -hy, hx, 0, 0])
    normalized = scale(aligned, xfact=1 / a, yfact=1 / b, origin=(0, 0))
    qx, qy = samples @ [hx, hy] / a, samples @ [-hy, hx] / b

    # Independent reference. At time t the normalized seed set is offset by a circle of radius t
    # and translated by c*t/a. Feasibility is monotone because the one-second ellipse contains zero.
    low, high = np.zeros(SAMPLES), np.full(SAMPLES, 10_000.0)
    assert np.all(shapely.distance(normalized, shapely.points(qx - c * high / a, qy)) <= high)
    for _ in range(BISECTION_STEPS):
        middle = (low + high) / 2
        hits = shapely.distance(normalized, shapely.points(qx - c * middle / a, qy)) <= middle
        high = np.where(hits, middle, high)
        low = np.where(hits, low, middle)
    expected = np.where(shapely.intersects_xy(normalized, qx, qy), 0, high)

    def reference_footprint(time):
        disk_offset = normalized.buffer(time, quad_segs=BUFFER_QUADRANT_SEGMENTS)
        return affine_transform(
            disk_offset, [hx * a, -hy * b, hy * a, hx * b, east + hx * c * time, north + hy * c * time],
        ).intersection(domain.coverage)

    x, y = samples[:, 0] + east, samples[:, 1] + north
    tracemalloc.start()
    started = perf_counter()
    field = MetricArrivalField(translate(seeds, east, north), domain.coverage, HORIZON_S, rates, (hx, hy), domain.geographic_mask)
    analytic = field.arrival_seconds(x, y)
    seconds = perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    exact_metrics = arrival_metrics(analytic, expected)
    assert exact_metrics["max_absolute_s"] <= TIME_TOLERANCE_S

    spatial = []
    reference = {time: reference_footprint(time) for time in (TIME_S // 2, TIME_S)}
    for cell in CELL_SIZES_M:
        tracemalloc.start()
        started = perf_counter()
        grid = make_grid(domain, cell, len(reference), field.work_per_sample)
        times = grid_times(field, grid)
        footprints = {
            time: selected_cells(times <= time, grid).union(field.seeds).intersection(domain.coverage)
            for time in reference
        }
        duration = perf_counter() - started
        _, grid_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        columns = np.floor((x - grid.origin_m[0]) / cell).astype(int)
        rows = np.floor((y - grid.origin_m[1]) / cell).astype(int)
        approximate = times[rows, columns]
        known = np.isfinite(approximate)
        frames = []
        for time, geometry in footprints.items():
            exact = reference[time]
            diff = geometry.area - exact.area
            frames.append({
                "offset_s": time, "iou": geometry.intersection(exact).area / geometry.union(exact).area,
                "area_error_m2": diff, "relative_area_error": diff / exact.area,
            })
        spatial.append({
            "cell_m": cell, "grid": asdict(grid), "grid_seconds": duration, "python_peak_bytes": grid_peak,
            "center_array_bytes": times.nbytes, "unknown_sample_count": int((~known).sum()),
            "cell_center_approximation": arrival_metrics(approximate[known], expected[known]), "frames": frames,
        })

    return {
        "experiment": experiment.label, "model": experiment.model, "bearing_grid_deg": experiment.bearing,
        "rates_m_s": asdict(rates), "seed_wkt_local_m": seeds.wkt,
        "analytic": {**exact_metrics, "seconds": seconds, "python_peak_bytes": peak}, "resolution": spatial,
    }


def run() -> dict:
    bounds = (26.985, 48.987, 27.015, 49.013)
    domain = MetricDomain("EPSG:32635", bounds)
    samples = np.random.default_rng(SEED).uniform(-850, 850, (SAMPLES, 2))
    west, south, east, north = bounds
    longitude = np.linspace(west, east, 129)
    latitude = np.linspace(south, north, 129)
    lon = np.r_[longitude, longitude, np.full(129, west), np.full(129, east)]
    lat = np.r_[np.full(129, south), np.full(129, north), latitude, latitude]
    x, y = domain.forward.transform(lon, lat)
    back_lon, back_lat = domain.inverse.transform(x, y)
    projection = pyproj.Proj("EPSG:32635").get_factors(lon, lat)
    return {
        "environment": {
            "system": platform.system(), "release": platform.release(), "architecture": platform.machine(),
            "logical_cpus": os.cpu_count(), "python": platform.python_version(), "numpy": np.__version__,
            "shapely": shapely.__version__, "geos": shapely.geos_version_string,
            "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str,
        },
        "configuration": {
            "random_seed": SEED, "sample_count": SAMPLES, "sample_range_local_m": [-850, 850],
            "offsets_s": [TIME_S // 2, TIME_S], "horizon_s": HORIZON_S, "frame_cell_sizes_m": CELL_SIZES_M,
            "bounds_lon_lat": bounds, "metric_crs": "EPSG:32635", "bisection_steps": BISECTION_STEPS,
            "buffer_quadrant_segments": BUFFER_QUADRANT_SEGMENTS, "analytic_time_tolerance_s": TIME_TOLERANCE_S,
        },
        "projection_checks": {
            "boundary_samples": len(lon),
            "max_roundtrip_deg": float(max(np.max(np.abs(back_lon - lon)), np.max(np.abs(back_lat - lat)))),
            "max_boundary_chord_distance_m": float(np.max(shapely.distance(domain.coverage.boundary, shapely.points(x, y)))),
            "max_sampled_meridional_scale_deviation": float(np.max(np.abs(projection.meridional_scale - 1))),
        },
        "results": [benchmark(experiment, domain, samples) for experiment in experiments()],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save JSON instead of printing it.")
    arguments = parser.parse_args()
    data = json.dumps(run(), indent=2, allow_nan=False) + "\n"
    if arguments.output is None:
        sys.stdout.write(data)
    else:
        arguments.output.write_text(data, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
