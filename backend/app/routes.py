"""Canonical route messages and binding to a verified, pinned forecast snapshot."""

from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from math import ceil, nextafter
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, WithJsonSchema, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.engines.routing import earliest_route
from app.forecasts.models import RequestTime
from app.forecasts.repository import StoredRoadClock
from app.geodata.models import EntityId, Latitude, Longitude, Point, Position, Text
from app.scenarios import Destination


class RouteOrigin(Point):
    coordinates: tuple[Annotated[Longitude, Field(strict=True)], Annotated[Latitude, Field(strict=True)]]


_REQUEST_TIME = TypeAdapter(RequestTime)


def _validate_utc_text(value: str) -> str:
    _REQUEST_TIME.validate_python(value)
    return value


RouteTime = Annotated[
    str, Field(strict=True), AfterValidator(_validate_utc_text),
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": "Z$"}),
]


class RouteRequest(BaseModel, extra="forbid"):
    incident_id: EntityId
    forecast_id: EntityId
    origin: RouteOrigin
    departure_time: RouteTime
    travel_mode: Literal["driving"]
    destination_id: EntityId | SkipJsonSchema[None] = None

    @field_validator("destination_id", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit the destination ID to let the backend select a destination.")
        return value


class RouteLine(BaseModel, extra="forbid"):
    type: Literal["LineString"]
    coordinates: Annotated[tuple[Position, ...], Field(min_length=2)]


class RouteOutcome(BaseModel, extra="forbid"):
    forecast_id: EntityId
    warnings: tuple[Text, ...]


NonnegativeNumber = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class RouteFound(RouteOutcome):
    status: Literal["route_found"]
    geometry: RouteLine
    destination: Destination
    distance_m: NonnegativeNumber
    duration_s: Annotated[int, Field(ge=0)]
    estimated_arrival_time: RouteTime
    minimum_time_margin_s: NonnegativeNumber | SkipJsonSchema[None] = None


class RouteUnavailable(RouteOutcome):
    status: Literal["no_route", "insufficient_data"]
    reason: Text


RouteResult = Annotated[RouteFound | RouteUnavailable, Field(discriminator="status")]


def route_warnings(margin_s: float, *, synthetic: bool = False) -> tuple[str, ...]:
    warnings = (
        "WHICH WAY is an experimental decision-support prototype. Follow current instructions from authorities.",
        f"The configured {margin_s:g} s temporal margin is a demonstration assumption without empirical validation.",
        "Driving times use the prepared road graph. Live traffic, turn restrictions and temporary closures are unverified.",
        "Endpoints must coincide with unique graph nodes. An eligible destination does not establish on-site conditions.",
    )
    if synthetic:
        return (*warnings, "The forecast and routes are for a synthetic demonstration.")
    return warnings


def _conservative_float(value: Fraction) -> float:
    rounded = float(value)
    if max(Fraction(rounded), Fraction(str(rounded))) > value:
        return nextafter(rounded, 0.0)
    return rounded


def evaluate_route(command: RouteRequest, clock: StoredRoadClock, margin_s: float) -> RouteFound | RouteUnavailable:
    snapshot = clock.snapshot
    synthetic = snapshot.inputs.scenario_type == "synthetic"
    warnings = route_warnings(margin_s, synthetic=synthetic)

    def insufficient(reason: str) -> RouteUnavailable:
        return RouteUnavailable(forecast_id=clock.forecast_id, status="insufficient_data", reason=reason, warnings=warnings)

    whole, point, digits = command.departure_time.removesuffix("Z").partition(".")
    departure = datetime.fromisoformat(whole + "Z")
    offset = departure - clock.reference_time
    departure_s = Fraction(offset // timedelta(microseconds=1), 1_000_000)
    if point:
        departure_s += Fraction(Decimal("0." + digits))
    if not 0 <= departure_s <= clock.horizon_s:
        return insufficient("Departure is outside the published forecast horizon.")

    node_at: dict[Position, str | None] = {}
    for node in clock.graph.nodes:
        node_at[node.position] = None if node.position in node_at else node.node_id
    origin = node_at.get(command.origin.coordinates)
    if origin is None:
        return insufficient("The origin does not identify a unique node in the pinned driving graph.")

    destination_ids = {item.destination_id for item in snapshot.destinations}
    if len(destination_ids) != len(snapshot.destinations):
        return insufficient("The pinned forecast contains ambiguous destination identifiers.")
    eligible = (
        item for item in snapshot.destinations
        if (command.destination_id is None or item.destination_id == command.destination_id)
        and (item.verification_status == "officially_verified" or (
            synthetic and item.verification_status == "demonstration"
        ))
    )
    goals: dict[str, Destination] = {}
    unmapped = False
    for item in sorted(eligible, key=lambda destination: destination.destination_id):
        node = node_at.get(item.position.coordinates)
        if node is None:
            unmapped = True
        else:
            goals.setdefault(node, item)
    if not goals:
        return insufficient("No eligible destination can be attached to a unique node in the pinned driving graph.")
    if origin in goals:
        return insufficient("The origin is at an eligible destination. The available data do not establish on-site conditions.")

    route = earliest_route(clock.graph, clock.edges, origin, set(goals), departure_s, clock.horizon_s, margin_s)
    if route == "insufficient_data" or (route == "no_route" and unmapped):
        return insufficient("The available coverage, destination attachment or forecast horizon does not resolve a route.")
    if route == "no_route":
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="no_route", warnings=warnings,
            reason="The known directed access and hazard restrictions rule out a route to the eligible destinations.",
        )

    duration = ceil(route.duration_s)
    try:
        arrival = departure + timedelta(seconds=duration)
    except OverflowError:
        return insufficient("The arrival time cannot be represented by the public forecast clock.")
    gap = route.minimum_margin_s
    return RouteFound(
        forecast_id=clock.forecast_id, status="route_found", warnings=warnings,
        geometry=RouteLine(type="LineString", coordinates=route.coordinates),
        destination=goals[route.destination_node], distance_m=route.distance_m, duration_s=duration,
        estimated_arrival_time=arrival.isoformat(timespec="seconds").removesuffix("+00:00") + point + digits + "Z",
        minimum_time_margin_s=_conservative_float(gap) if gap is not None else None,
    )
