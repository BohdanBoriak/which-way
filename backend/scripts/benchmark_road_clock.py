"""Run from backend with python -m scripts.benchmark_road_clock."""

import argparse
import json
import platform
from collections import Counter
from math import cos, radians, sin
from pathlib import Path
from time import perf_counter

import numpy as np
import pyproj
import shapely
from shapely.geometry import LineString, Point, box

from app.engines.contracts import ForecastConfig, SpreadRates
from app.engines.detection import detect
from app.engines.forecast import forecast
from app.engines.forecast_field import MetricArrivalField
from app.engines.forecast_spatial import MetricDomain
from app.engines.road_clock import RoadClockParameters, plan
from app.engines.road_exposure import ContactSolver, buffered_exposure
from app.geodata.models import RoadEdge, RoadNetwork, RoadNode
from app.scenarios import load_demo


BENCHMARK_SEED = 3003


def analytical_cases() -> dict:
    trials = []
    started = perf_counter()
    for rates in (SpreadRates(2, 2, 2), SpreadRates(4, 1, 2), SpreadRates(2.3, 0.4, 1.3)):
        for heading_degrees in (0, 30, 120):
            angle = radians(heading_degrees)
            hx, hy = cos(angle), sin(angle)
            field = MetricArrivalField(Point(0, 0), box(-500, -500, 500, 500), 400, rates, (hx, hy))
            solver = ContactSolver(field, 0.001)
            for road_normal_degrees in (0, 70, 175, 250):
                radians_n = radians(road_normal_degrees)
                nx, ny = cos(radians_n), sin(radians_n)
                a = (rates.head_m_s + rates.back_m_s) / 2
                c = (rates.head_m_s - rates.back_m_s) / 2
                normal_parallel = cos(radians_n - angle)
                normal_perpendicular = sin(radians_n - angle)
                support = c * normal_parallel + (
                    (a * normal_parallel)**2 + (rates.transverse_m_s * normal_perpendicular)**2
                )**0.5
                # A long segment holds the supporting point even for the smallest directional rate.
                line = LineString([(35 * nx + k * ny, 35 * ny - k * nx) for k in (-400, 400)])
                for radius in (0.0, 15.0, 30.0):
                    expected = (35 - radius) / support
                    contact = solver.bounds(buffered_exposure(line, radius))
                    assert contact.lower_s <= expected <= contact.upper_s
                    trials.append((expected, contact.lower_s, contact.upper_s))
    expected, lower, upper = np.asarray(trials).T
    return {
        "cases": len(trials), "seconds": perf_counter() - started, "unknown_count": 0,
        "max_absolute_lower_error_s": float(np.max(np.abs(lower - expected))),
        "max_absolute_upper_error_s": float(np.max(np.abs(upper - expected))),
        "max_late_lower_error_s": max(0.0, float(np.max(lower - expected))),
        "mean_interval_width_s": float(np.mean(upper - lower)),
        "max_interval_width_s": float(np.max(upper - lower)),
        "time_tolerance_s": 0.001,
    }


def large_graph() -> dict:
    count = 5_000
    inputs = load_demo().inputs
    config = ForecastConfig(inputs.forecast_reference_time, 1800, 900)
    evidence = detect(inputs, inputs.observations[0], config.reference_time)
    modeled = forecast(evidence, inputs, config)
    domain = MetricDomain(inputs.metric_crs, inputs.bounds)
    center = modeled.arrival_field.seeds
    rng = np.random.default_rng(BENCHMARK_SEED)
    xy = rng.uniform(-1_000, 1_000, size=(count, 2)) + [center.x, center.y]
    length = rng.uniform(20, 100, size=count)
    heading = rng.uniform(0, 2 * np.pi, size=count)
    end = xy + np.column_stack((np.cos(heading), np.sin(heading))) * length[:, None]
    a_lon, a_lat = domain.inverse.transform(xy[:, 0], xy[:, 1])
    b_lon, b_lat = domain.inverse.transform(end[:, 0], end[:, 1])

    nodes, edges = [], []
    for index, (ax, ay, bx, by, metres) in enumerate(zip(a_lon, a_lat, b_lon, b_lat, length)):
        a, b = RoadNode(node_id=f"a_{index}", position=(ax, ay)), RoadNode(node_id=f"b_{index}", position=(bx, by))
        nodes.extend((a, b))
        edges.extend(
            RoadEdge(
                edge_id=f"{origin.node_id}_to_{target.node_id}", from_node_id=origin.node_id, to_node_id=target.node_id,
                coordinates=(origin.position, target.position), length_m=metres, speed_m_s=10,
                travel_time_s=metres / 10, speed_basis="synthetic",
            )
            for origin, target in ((a, b), (b, a))
        )
    graph = RoadNetwork(source_id=inputs.road_network.source_id, nodes=nodes, edges=edges)
    parameters = RoadClockParameters()
    started = perf_counter()
    result = plan(modeled, graph, (), config, parameters=parameters)
    seconds = perf_counter() - started
    status = Counter(edge.availability_status for edge in result.road_clock)
    reasons = Counter(edge.reason for edge in result.road_clock if edge.reason)
    widths = [
        edge.upper_bound_s - edge.lower_bound_s for edge in result.road_clock
        if edge.lower_bound_s is not None and edge.upper_bound_s is not None
    ]
    assert len(result.road_clock) == 2 * count
    return {
        "seed": BENCHMARK_SEED, "unique_geometries": count, "directed_edges": len(graph.edges),
        "model": modeled.model_name, "horizon_s": modeled.horizon_s, "model_rates_m_s": vars(modeled.metadata.rates),
        "radius_m": parameters.exposure_buffer_m, "time_tolerance_s": parameters.time_tolerance_s,
        "seconds": seconds, "directed_edges_per_second": len(graph.edges) / seconds,
        "status_counts": dict(status), "unknown_count": status["unknown"], "unknown_reasons": dict(reasons),
        "mean_interval_width_s": float(np.mean(widths)), "max_interval_width_s": float(np.max(widths)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = {
        "environment": {
            "system": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
            "numpy": np.__version__, "shapely": shapely.__version__, "geos": shapely.geos_version_string,
            "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str,
        },
        "analytical_cases": analytical_cases(), "large_graph": large_graph(),
    }
    encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8", newline="\n")
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
