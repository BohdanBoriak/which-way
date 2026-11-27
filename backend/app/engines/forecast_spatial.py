"""Regional UTM coverage and deterministic cell-center forecast frames."""

from collections.abc import Iterable, Iterator
from math import ceil, floor, hypot, isfinite

import numpy as np
from numpy.typing import NDArray
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import ProjError
from shapely import box, get_coordinates, segmentize, transform, union_all
from shapely.errors import GEOSException
from shapely.geometry import MultiPolygon as MetricMultiPolygon
from shapely.geometry import Point as MetricPoint
from shapely.geometry import Polygon as MetricPolygon
from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

from app.engines.contracts import ForecastError, FrameGrid, HazardFrame
from app.engines.forecast_field import MetricArrivalField
from app.geodata.models import Bounds, MultiPolygon, ObservationGeometry, Point, Polygon, Position


PROJECTION_SPACING_M = 500.0
MAX_REGION_SIDE_M = 200_000
MAX_SEED_VERTICES = 4096
MAX_GRID_CELLS = 65_536
MAX_GRID_FRAME_WORK = 8_000_000
MAX_ARRIVAL_WORK = 20_000_000
MAX_FRAME_VERTICES = 200_000


class InvalidForecastProjection(ForecastError):
    code = "invalid_forecast_projection"
    public_message = "The forecast region or geometry cannot be evaluated in its metric coordinate system."


class ForecastResourceLimit(ForecastError):
    code = "forecast_resource_limit"
    public_message = "The forecast exceeds its configured spatial or temporal resource limits."


class MetricDomain:
    def __init__(self, crs_name: str, bounds: Bounds) -> None:
        try:
            projection = CRS.from_user_input(crs_name)
        except ProjError as error:
            raise InvalidForecastProjection("Unknown forecast CRS.") from error
        if not projection.is_projected or not projection.utm_zone or any(
            axis.unit_conversion_factor != 1 for axis in projection.axis_info[:2]
        ) or projection.area_of_use is None:
            raise InvalidForecastProjection("Forecast requires a metre-based UTM CRS with a defined area of use.")
        west, south, east, north = bounds
        u_west, u_south, u_east, u_north = projection.area_of_use.bounds
        if not (u_west <= west < east <= u_east and u_south <= south < north <= u_north):
            raise InvalidForecastProjection("Scenario bounds lie outside the selected UTM zone or hemisphere.")
        self.bounds = bounds
        self.forward = Transformer.from_crs("EPSG:4326", projection, always_xy=True)
        self.inverse = Transformer.from_crs(projection, "EPSG:4326", always_xy=True)
        corners = ((west, south), (east, south), (east, north), (west, north), (west, south))
        self.coverage = MetricPolygon(self.project_path(corners))
        xmin, ymin, xmax, ymax = self.coverage.bounds
        if max(xmax - xmin, ymax - ymin) > MAX_REGION_SIDE_M:
            raise ForecastResourceLimit("The projected regional footprint exceeds the supported side length.")
        if not self.coverage.is_valid or self.coverage.is_empty:
            raise InvalidForecastProjection("Projected coverage is invalid.")

    def project_path(self, coordinates: tuple[Position, ...]) -> tuple[Position, ...]:
        """Project a geographic path, densifying its segments using the shared forecast rule."""
        x, y = self.forward.transform(*zip(*coordinates), errcheck=True)
        pieces = tuple(max(1, ceil(hypot(x1 - x0, y1 - y0) / PROJECTION_SPACING_M))
                       for x0, y0, x1, y1 in zip(x, y, x[1:], y[1:]))
        if sum(pieces) >= MAX_SEED_VERTICES:
            raise ForecastResourceLimit("Projection densification would exceed the vertex budget.")
        geographic = [
            (lon0 + (lon1 - lon0) * j / count, lat0 + (lat1 - lat0) * j / count)
            for ((lon0, lat0), (lon1, lat1)), count in zip(zip(coordinates, coordinates[1:]), pieces)
            for j in range(count)
        ]
        geographic.append(coordinates[-1])
        return tuple(zip(*self.forward.transform(*zip(*geographic), errcheck=True)))

    def project(self, geometry: ObservationGeometry) -> BaseGeometry:
        if isinstance(geometry, Point):
            return MetricPoint(self.forward.transform(*geometry.coordinates, errcheck=True))
        polys = (geometry.coordinates,) if isinstance(geometry, Polygon) else geometry.coordinates
        projected = []
        for shell, *holes in polys:
            projected.append(MetricPolygon(self.project_path(shell), [self.project_path(hole) for hole in holes]))
        return projected[0] if isinstance(geometry, Polygon) else MetricMultiPolygon(projected)

    def geographic_mask(self, x: NDArray[np.float64], y: NDArray[np.float64]) -> NDArray[np.bool_]:
        lon, lat = self.inverse.transform(x, y)
        west, south, east, north = self.bounds
        epsilon = 1e-10  # Geographic round-trip tolerance, not a metric propagation buffer.
        return (west - epsilon <= lon) & (lon <= east + epsilon) & (south - epsilon <= lat) & (lat <= north + epsilon)

    def wind_heading(self, from_deg: float) -> tuple[float, float]:
        west, south, east, north = self.bounds
        lon, lat = (west + east) / 2, (south + north) / 2
        bearing = (from_deg + 180) % 360
        earth = Geod(ellps="WGS84")
        lon0, lat0, _ = earth.fwd(lon, lat, (bearing + 180) % 360, 50)
        lon1, lat1, _ = earth.fwd(lon, lat, bearing, 50)
        x, y = self.forward.transform([lon0, lon1], [lat0, lat1], errcheck=True)
        dx, dy = x[1] - x[0], y[1] - y[0]
        length = hypot(dx, dy)
        if not isfinite(length) or length == 0:
            raise InvalidForecastProjection("Unable to project the true wind heading.")
        return dx / length, dy / length


def project_seeds(domain: MetricDomain, seeds: Iterable[ObservationGeometry]) -> BaseGeometry:
    projected = []
    vertices = 0
    for seed in seeds:
        geom = domain.project(seed)
        xy = get_coordinates(geom)
        vertices += len(xy)
        if vertices > MAX_SEED_VERTICES:
            raise ForecastResourceLimit("The forecast exceeds the projected seed vertex budget.")
        if not np.isfinite(xy).all() or geom.is_empty or not geom.is_valid:
            raise InvalidForecastProjection("A projected initialization geometry is invalid.")
        projected.append(geom)
    result = union_all(projected)
    if len(get_coordinates(result)) > MAX_SEED_VERTICES:
        raise ForecastResourceLimit("The union exceeds the projected seed vertex budget.")
    return result


def make_grid(domain: MetricDomain, cell_size: float, frame_count: int, work_per_sample: int) -> FrameGrid:
    xmin, ymin, xmax, ymax = domain.coverage.bounds
    ox, oy = floor(xmin / cell_size) * cell_size, floor(ymin / cell_size) * cell_size
    width, height = ceil((xmax - ox) / cell_size), ceil((ymax - oy) / cell_size)
    cells = width * height
    if cells > MAX_GRID_CELLS or cells * frame_count > MAX_GRID_FRAME_WORK or cells * work_per_sample > MAX_ARRIVAL_WORK:
        raise ForecastResourceLimit("Requested resolution and domain exceed the grid or evaluation budget.")
    return FrameGrid((ox, oy), cell_size, width, height)


def grid_times(field: MetricArrivalField, grid: FrameGrid) -> NDArray[np.float64]:
    ox, oy = grid.origin_m
    x = ox + (np.arange(grid.width) + 0.5) * grid.cell_size_m
    y = oy + (np.arange(grid.height) + 0.5) * grid.cell_size_m
    return field.arrival_seconds(x[None, :], y[:, None])


def selected_cells(mask: NDArray[np.bool_], grid: FrameGrid) -> BaseGeometry:
    # Dissolve horizontal runs. The selected cells form nested sets as time increases.
    rows, columns = np.nonzero(np.diff(mask, axis=1, prepend=False, append=False))
    if not len(rows):
        return MetricPolygon()
    ox, oy = grid.origin_m
    edge = grid.cell_size_m
    bottoms = oy + rows[::2] * edge
    tops = oy + (rows[::2] + 1) * edge
    left = ox + columns[::2] * edge
    right = ox + columns[1::2] * edge
    return union_all(box(left, bottoms, right, tops))


def _polygon_parts(geometry: BaseGeometry) -> Iterator[BaseGeometry]:
    if geometry.geom_type == "Polygon" and not geometry.is_empty:
        yield geometry
    elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in geometry.geoms:
            yield from _polygon_parts(part)


def _public_frame(metric: BaseGeometry, domain: MetricDomain, offset: int) -> HazardFrame | None:
    polygonal = union_all(list(_polygon_parts(metric.intersection(domain.coverage))))
    if polygonal.is_empty:
        return None
    dense = segmentize(polygonal, PROJECTION_SPACING_M)
    geographic = transform(dense, domain.inverse.transform, interleaved=False)
    if not geographic.is_valid:
        raise InvalidForecastProjection("Inverse-projected forecast geometry has invalid topology.")
    clipped = union_all(list(_polygon_parts(geographic.intersection(box(*domain.bounds)))))
    if clipped.is_empty:
        return None
    if not clipped.is_valid:
        raise InvalidForecastProjection("Forecast geometry is invalid after scenario clipping.")
    geojson = mapping(clipped)
    geometry = Polygon.model_validate(geojson) if clipped.geom_type == "Polygon" else MultiPolygon.model_validate(geojson)
    return HazardFrame(offset, geometry)


def forecast_frames(
    field: MetricArrivalField, domain: MetricDomain, grid: FrameGrid, offsets: range,
) -> tuple[HazardFrame, ...]:
    times = grid_times(field, grid)
    initial = union_all(list(_polygon_parts(field.seeds)))
    frames = []
    vertices = 0
    for offset in offsets:
        try:
            footprint = initial if not offset else initial.union(selected_cells(times <= offset, grid))
            frame = _public_frame(footprint, domain, offset)
        except (GEOSException, ProjError) as error:
            raise InvalidForecastProjection("Forecast frame generation failed.") from error
        if frame is not None:
            polygons = (frame.geometry.coordinates,) if isinstance(frame.geometry, Polygon) else frame.geometry.coordinates
            vertices += sum(len(ring) for poly in polygons for ring in poly)
            if vertices > MAX_FRAME_VERTICES:
                raise ForecastResourceLimit("The output exceeds the forecast frame vertex budget.")
        frames.append(frame if frame is not None else HazardFrame(offset, None))
    return tuple(frames)
