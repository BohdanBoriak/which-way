"""Canonical route messages and binding to a verified, pinned forecast snapshot."""

from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from math import ceil, inf, nextafter
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, WithJsonSchema, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.engines.destinations import bind_destinations, unique_nodes
from app.engines.origin import OriginAttachment, attach_origin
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


NonnegativeNumber = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class RouteOutcome(BaseModel, extra="forbid"):
    forecast_id: EntityId
    warnings: tuple[Text, ...]
    # Straight-line metres from the requested origin to the attached graph node. Present only when attached.
    origin_attachment_m: NonnegativeNumber | SkipJsonSchema[None] = None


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


def route_warnings(
    margin_s: float, *, synthetic: bool = False, historical: bool = False, current: bool = False,
) -> tuple[str, ...]:
    warnings = (
        "WHICH WAY is an experimental decision-support prototype. Follow current instructions from authorities.",
        f"The configured {margin_s:g} s temporal margin is a demonstration assumption without empirical validation.",
        "Driving times use the prepared road graph. Live traffic, turn restrictions and temporary closures are unverified.",
        "Destinations must coincide with unique graph nodes. An eligible destination does not establish on-site conditions.",
    )
    if synthetic:
        return (*warnings, "The forecast and routes are for a synthetic demonstration.")
    if historical:
        return (
            *warnings,
            "Historical replay: destinations are real places that are not officially verified as safe or open.",
        )
    if current:
        return (
            *warnings,
            "Current event from live data: destinations are real places that are not officially verified as safe or open.",
        )
    return warnings


def attachment_warning(distance_m: float) -> str:
    return (
        f"Start attached to the nearest road node {round(distance_m):d} m away; "
        "the access leg to it is not evaluated against the hazard."
    )


def outside_network_reason(max_distance_m: float) -> str:
    return (
        f"The origin is outside the road network: no drivable road node lies within {max_distance_m:g} m "
        "(origin_outside_road_network)."
    )


UNMATCHED_ORIGIN = "The origin does not identify a unique node in the pinned driving graph."


def resolve_origin(
    command: RouteRequest, clock: StoredRoadClock, departure_s: Fraction, attach_m: float,
) -> tuple[str, OriginAttachment | None] | str:
    """Return the exact origin node, or the attached node, or the reason for insufficient data."""
    node_at = unique_nodes(clock.graph)
    position = command.origin.coordinates
    if position in node_at:
        exact = node_at[position]
        return (exact, None) if exact is not None else UNMATCHED_ORIGIN
    if attach_m <= 0:
        return UNMATCHED_ORIGIN
    attached = attach_origin(
        clock.graph, clock.edges, clock.snapshot.inputs.metric_crs, position, departure_s, attach_m,
    )
    if attached is None:
        return outside_network_reason(attach_m)
    return attached.node_id, attached


def _conservative_float(value: Fraction) -> float:
    rounded = float(value)
    if max(Fraction(rounded), Fraction(str(rounded))) > value:
        return nextafter(rounded, -inf)
    return rounded


def route_departure(departure_time: str, reference_time: datetime) -> tuple[datetime, str, Fraction]:
    whole, point, digits = departure_time.removesuffix("Z").partition(".")
    departure = datetime.fromisoformat(whole + "Z")
    offset = departure - reference_time
    departure_s = Fraction(offset // timedelta(microseconds=1), 1_000_000)
    if point:
        departure_s += Fraction(Decimal("0." + digits))
    return departure, point + digits, departure_s


def evaluate_route(
    command: RouteRequest, clock: StoredRoadClock, margin_s: float, attach_m: float = 0,
) -> RouteFound | RouteUnavailable:
    """Evaluate a pinned route. With attach_m > 0 an off-graph origin attaches to the nearest drivable node.

    Distance, duration and arrival then cover only the graph path from the attached node.
    """
    snapshot = clock.snapshot
    synthetic = snapshot.inputs.scenario_type == "synthetic"
    warnings = route_warnings(
        margin_s, synthetic=synthetic, historical=snapshot.inputs.scenario_type == "historical",
        current=snapshot.inputs.scenario_type == "current",
    )

    attachment: dict[str, float] = {}

    def insufficient(reason: str) -> RouteUnavailable:
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="insufficient_data", reason=reason, warnings=warnings, **attachment,
        )

    departure, subsecond, departure_s = route_departure(command.departure_time, clock.reference_time)
    if not 0 <= departure_s <= clock.horizon_s:
        return insufficient("Departure is outside the published forecast horizon.")

    resolved = resolve_origin(command, clock, departure_s, attach_m)
    if isinstance(resolved, str):
        return insufficient(resolved)
    origin, attached = resolved
    if attached is not None:
        warnings = (*warnings, attachment_warning(attached.distance_m))
        attachment["origin_attachment_m"] = round(attached.distance_m, 1)
    node_at = unique_nodes(clock.graph)

    destination_ids = {item.destination_id for item in snapshot.destinations}
    if len(destination_ids) != len(snapshot.destinations):
        return insufficient("The pinned forecast contains ambiguous destination identifiers.")
    goals, unmapped = bind_destinations(
        snapshot.destinations, node_at, snapshot.inputs.scenario_type, command.destination_id,
    )
    if not goals:
        return insufficient("No eligible destination can be attached to a unique node in the pinned driving graph.")
    if origin in goals:
        return insufficient("The origin is at an eligible destination. The available data do not establish on-site conditions.")

    route = earliest_route(clock.graph, clock.edges, origin, set(goals), departure_s, clock.horizon_s, margin_s)
    if route == "insufficient_data" or (route == "no_route" and unmapped):
        return insufficient("The available coverage, destination attachment or forecast horizon does not resolve a route.")
    if route == "no_route":
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="no_route", warnings=warnings, **attachment,
            reason="The known directed access and hazard restrictions rule out a route to the eligible destinations.",
        )

    duration = ceil(route.duration_s)
    try:
        arrival = departure + timedelta(seconds=duration)
    except OverflowError:
        return insufficient("The arrival time cannot be represented by the public forecast clock.")
    gap = route.minimum_margin_s
    return RouteFound(
        forecast_id=clock.forecast_id, status="route_found", warnings=warnings, **attachment,
        geometry=RouteLine(type="LineString", coordinates=route.coordinates),
        destination=goals[route.destination_node], distance_m=route.distance_m, duration_s=duration,
        estimated_arrival_time=arrival.isoformat(timespec="seconds").removesuffix("+00:00") + subsecond + "Z",
        minimum_time_margin_s=_conservative_float(gap) if gap is not None else None,
    )
