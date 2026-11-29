"""Canonical route messages and binding to a verified, pinned forecast snapshot."""

from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor, ceil, inf, nextafter
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, WithJsonSchema, field_validator
from pydantic.json_schema import SkipJsonSchema

from app.engines.destinations import bind_destinations, unique_nodes
from app.engines.origin import OriginAttachment, attach_origin
from app.engines.destination_safety import (
    DETECTION_STANDOFF_M, FALLBACK_CLEARANCE_S, SAFETY_RADIUS_M, DestinationSafety, classify_destinations,
    fallback_allowed, hazard_clock, nearest_detection_m,
)
from app.engines.routing import RoutePath, TravelMode, earliest_route, supports_mode
from app.forecasts.models import RequestTime
from app.forecasts.repository import StoredRoadClock
from app.geodata.models import EntityId, Latitude, Longitude, Point, Position, Text
from app.geodata.osm import WALKING_SPEED_M_S
from app.route_summary import FireArea, RouteSummary, observation_fire, summarize_route
from app.safe_points import RouteDestination, WalkingRules, safe_point_destination, safe_points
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


class RouteOptionsRequest(BaseModel, extra="forbid"):
    """One origin and departure, evaluated for every travel mode."""

    incident_id: EntityId
    forecast_id: EntityId
    origin: RouteOrigin
    departure_time: RouteTime
    destination_id: EntityId | SkipJsonSchema[None] = None

    @field_validator("destination_id", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Omit the destination ID to let the backend select a destination.")
        return value

    def for_mode(self, travel_mode: TravelMode) -> "RouteRequest":
        return RouteRequest(**self.model_dump(exclude_none=True), travel_mode=travel_mode)


class RouteRequest(RouteOptionsRequest):
    travel_mode: TravelMode


class RouteLine(BaseModel, extra="forbid"):
    type: Literal["LineString"]
    coordinates: Annotated[tuple[Position, ...], Field(min_length=2)]


NonnegativeNumber = Annotated[float, Field(ge=0, allow_inf_nan=False)]


RiskLevel = Literal["safe", "caution", "unsafe"]
RiskSeverity = Literal["info", "caution", "unsafe"]
RiskCode = Literal[
    "outside_modeled_spread", "destination_at_risk", "fallback_destination", "destination_unknown_coverage",
    "near_active_detection", "access_leg_unevaluated", "unverified_destination",
    "no_safe_route", "no_route", "insufficient_data", "outside_forecast", "origin_outside_road_network",
    "mode_not_supported", "walking_too_far", "safe_point_destination", "already_outside_fire",
]
_LEVEL_OF: dict[str, RiskLevel] = {"info": "safe", "caution": "caution", "unsafe": "unsafe"}
_RANK = {"safe": 0, "caution": 1, "unsafe": 2}


class RouteRiskReason(BaseModel, extra="forbid"):
    code: RiskCode
    severity: RiskSeverity
    message: Text
    # Modeled hazard time at the destination for destination_at_risk; omitted otherwise.
    at: RouteTime | SkipJsonSchema[None] = None


class RouteRisk(BaseModel, extra="forbid"):
    level: RiskLevel
    reasons: tuple[RouteRiskReason, ...]


def route_risk(reasons: tuple[RouteRiskReason, ...]) -> RouteRisk:
    """Level is the highest severity over the reasons (informational reasons keep it safe)."""
    level: RiskLevel = "safe"
    for item in reasons:
        candidate = _LEVEL_OF[item.severity]
        if _RANK[candidate] > _RANK[level]:
            level = candidate
    return RouteRisk(level=level, reasons=reasons)


def risk_reason(code: RiskCode, severity: RiskSeverity, message: str, at: str | None = None) -> RouteRiskReason:
    return RouteRiskReason(code=code, severity=severity, message=message, at=at)


def hazard_time(reference_time: datetime, hazard_s: float) -> str:
    """UTC time of the modeled hazard, rounded down to the second so it is never later than modeled."""
    return (reference_time + timedelta(seconds=int(hazard_s))).strftime("%Y-%m-%dT%H:%M:%SZ")


# Beyond this distance the unevaluated access leg to the attached road node raises the level to caution.
ACCESS_LEG_CAUTION_M = 500.0


def attachment_risk(distance_m: float) -> RouteRiskReason:
    return risk_reason(
        "access_leg_unevaluated", "caution" if distance_m > ACCESS_LEG_CAUTION_M else "info",
        f"The first {round(distance_m):d} m to the road network are not checked against the fire.",
    )


class RouteOutcome(BaseModel, extra="forbid"):
    forecast_id: EntityId
    # Echo of the requested travel mode. Optional so that earlier clients and fixtures stay valid.
    travel_mode: TravelMode | SkipJsonSchema[None] = None
    warnings: tuple[Text, ...]
    # Structured summary of the same decisions that produce the warnings or the reason. Additive and optional.
    risk: RouteRisk | SkipJsonSchema[None] = None
    # Straight-line metres from the requested origin to the attached graph node. Present only when attached.
    origin_attachment_m: NonnegativeNumber | SkipJsonSchema[None] = None


class RouteFound(RouteOutcome):
    status: Literal["route_found"]
    geometry: RouteLine
    destination: RouteDestination
    distance_m: NonnegativeNumber
    duration_s: Annotated[int, Field(ge=0)]
    estimated_arrival_time: RouteTime
    minimum_time_margin_s: NonnegativeNumber | SkipJsonSchema[None] = None
    # Road types along the route and its distance from the fire. Additive and optional.
    route_summary: RouteSummary | SkipJsonSchema[None] = None


class RouteUnavailable(RouteOutcome):
    # already_safe: walking only; the start already qualifies as a safe point, so no route is needed.
    status: Literal["no_route", "insufficient_data", "already_safe"]
    reason: Text


RouteResult = Annotated[RouteFound | RouteUnavailable, Field(discriminator="status")]


class RouteOptions(BaseModel, extra="forbid"):
    """Driving and walking results for the same origin and departure, each as returned by a single route request."""

    driving: RouteResult
    walking: RouteResult


DRIVING_TIMES_WARNING = (
    "Driving times use the prepared road graph. Live traffic, turn restrictions and temporary closures are unverified."
)
WALKING_TIMES_WARNING = (
    f"Walking times assume {WALKING_SPEED_M_S:g} m/s on mapped paths and roads; terrain, smoke, crowding and "
    "fitness are not modeled. Allow extra time and leave earlier than for driving."
)
MODE_NOT_SUPPORTED = (
    "Walking routes are not available for this scenario's road data: the prepared graph has no walkable edges "
    "(mode_not_supported)."
)


def route_warnings(
    margin_s: float, *, synthetic: bool = False, historical: bool = False, current: bool = False,
    travel_mode: TravelMode = "driving",
) -> tuple[str, ...]:
    warnings = (
        "WHICH WAY is an experimental decision-support prototype. Follow current instructions from authorities.",
        f"The configured {margin_s:g} s temporal margin is a demonstration assumption without empirical validation.",
        WALKING_TIMES_WARNING if travel_mode == "walking" else DRIVING_TIMES_WARNING,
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


def outside_network_reason(max_distance_m: float, travel_mode: TravelMode = "driving") -> str:
    kind = "walkable" if travel_mode == "walking" else "drivable"
    return (
        f"The origin is outside the road network: no {kind} road node lies within {max_distance_m:g} m "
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
        command.travel_mode,
    )
    if attached is None:
        return outside_network_reason(attach_m, command.travel_mode)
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


def already_safe_reason(fire_m: float) -> str:
    return (
        f"You are already outside the modeled fire area, about {floor(fire_m / 100) / 10:.1f} km from the fire. "
        "A walking route is not needed now. Follow official instructions."
    )


def walking_too_far_reason(max_m: float) -> str:
    return f"No safe point within {max_m / 1000:g} km on foot. Driving may be needed."


def _choose_route(
    command: RouteRequest, clock: StoredRoadClock, origin: str, goals: dict[str, Destination],
    departure_s: Fraction, margin_s: float, safe_nodes: dict[str, float] | None = None,
    max_distance_m: float | None = None,
) -> tuple[RoutePath | str, tuple[str, ...], tuple[RouteRiskReason, ...]]:
    """Prefer destinations outside the modeled spread; fall back to at-risk ones only with ample clearance.

    Earliest arrival at a node does not depend on the other goals, so dropping a goal and searching again is exact.
    Returns a RoutePath or "no_route" / "insufficient_data" / "destinations_at_risk", with explanatory warnings
    and the matching structured risk reasons.

    Walking safe points (safe_nodes, already classified safe within the horizon) join the safe tier, and with
    max_distance_m only paths up to that length count ("too_far" when only longer paths reach a destination).
    """
    safety = classify_destinations(clock.graph, clock.edges, goals)
    candidates = set(goals)
    for node in safe_nodes or {}:
        if node not in goals:
            safety[node] = DestinationSafety("safe_within_horizon")
            candidates.add(node)
    hours = f"{clock.horizon_s / 3600:g} h"

    def search(nodes: set[str]) -> RoutePath | str:
        return earliest_route(
            clock.graph, clock.edges, origin, nodes, departure_s, clock.horizon_s, margin_s, command.travel_mode,
            max_distance_m,
        )

    def at_risk_note(node: str, path: RoutePath) -> tuple[str, RouteRiskReason]:
        name = goals[node].name
        hazard_s = safety[node].hazard_s or 0.0
        moment = hazard_clock(clock.reference_time, hazard_s)
        at = hazard_time(clock.reference_time, hazard_s)
        arrival_s = float(path.duration_s + departure_s)
        if not fallback_allowed(safety[node], arrival_s, margin_s, 0.0):
            return (
                f"Destination {name} may be reached by the modeled fire at {moment}, before or right after the "
                "estimated arrival; choose another destination."
            ), risk_reason(
                "destination_at_risk", "unsafe", "The fire may reach the destination before or right after arrival.", at,
            )
        if not fallback_allowed(safety[node], arrival_s, margin_s):
            minutes = int((hazard_s - arrival_s) // 60)
            return (
                f"Destination {name} may be reached by the modeled fire at {moment}, only "
                f"{minutes} min after the estimated arrival; do not stay there, "
                "continue beyond it as soon as possible."
            ), risk_reason(
                "destination_at_risk", "unsafe",
                f"The fire may reach the destination {minutes} min after arrival; do not stay there.", at,
            )
        return (
            f"Destination {name} may be reached by the modeled fire at {moment}; continue beyond it if possible."
        ), risk_reason(
            "destination_at_risk", "caution", "The fire may reach the destination later; continue beyond it.", at,
        )

    def explain(node: str, path: RoutePath) -> tuple[RoutePath, tuple[str, ...], tuple[RouteRiskReason, ...]]:
        status = safety[node].status
        if status == "safe_within_horizon":
            return path, (
                f"Destination chosen outside the modeled fire spread within the {hours} forecast "
                f"(no modeled hazard on roads within {SAFETY_RADIUS_M:g} m of it).",
            ), (risk_reason(
                "outside_modeled_spread", "info", f"The destination is outside the modeled fire spread for {hours}.",
            ),)
        if status == "unknown":
            return path, (
                f"The forecast does not cover the surroundings of destination {goals[node].name}; "
                "its exposure to the fire is unknown.",
            ), (risk_reason(
                "destination_unknown_coverage", "caution", "The forecast does not cover the destination surroundings.",
            ),)
        note, reason = at_risk_note(node, path)
        return path, (note,), (reason,)

    if command.destination_id is not None:
        route = search(set(goals))
        if isinstance(route, RoutePath):
            return explain(route.destination_node, route)
        return route, (), ()

    tiers = (
        {node for node in candidates if safety[node].status == "safe_within_horizon"},
        {node for node in goals if safety[node].status == "unknown"},
    )
    for tier in tiers:
        if tier:
            route = search(tier)
            if isinstance(route, RoutePath):
                return explain(route.destination_node, route)
    # At-risk destinations in arrival order: the first with ample clearance, else the first the hazard reaches
    # no earlier than the configured margin after arrival (last resort). Never one reached before that.
    remaining = {node for node in goals if safety[node].status == "at_risk"}
    last_resort: RoutePath | None = None
    while remaining:
        route = search(remaining)
        if not isinstance(route, RoutePath):
            break
        arrival_s = float(departure_s + route.duration_s)
        if fallback_allowed(safety[route.destination_node], arrival_s, margin_s):
            last_resort = route
            break
        if last_resort is None and fallback_allowed(safety[route.destination_node], arrival_s, margin_s, 0.0):
            last_resort = route
        remaining.discard(route.destination_node)
    if last_resort is not None:
        note, reason = at_risk_note(last_resort.destination_node, last_resort)
        return last_resort, (
            f"No destination outside the modeled fire spread is reachable within the {hours} forecast.", note,
        ), (
            risk_reason(
                "fallback_destination", "caution", f"No destination outside the modeled spread is reachable within {hours}.",
            ),
            reason,
        )
    overall = search(candidates)
    if isinstance(overall, RoutePath):
        note, reason = at_risk_note(overall.destination_node, overall)
        return "destinations_at_risk", (note,), (reason,)
    return overall, (), ()


def evaluate_route(
    command: RouteRequest, clock: StoredRoadClock, margin_s: float, attach_m: float = 0, *,
    walking: WalkingRules | None = None, fire: FireArea | None = None,
) -> RouteFound | RouteUnavailable:
    """Evaluate a pinned route in the requested travel mode and echo the mode in the result.

    With attach_m > 0 an off-graph origin attaches to the nearest node usable by the mode. Distance, duration and
    arrival then cover only the graph path from the attached node. Walking uses the same Road Clock exposures,
    destination safety and configured margin as driving, with walking times on walkable edges.

    Walking without a requested destination also considers safe points (walkable nodes safe within the horizon and
    at least walking.min_fire_m from the fire; none without fire geometry) and caps the route at walking.max_m.
    """
    # Without published hazard frames (direct engine calls) the fire is the clock's observations only.
    result = _evaluate_route(
        command, clock, margin_s, attach_m, walking or WalkingRules(),
        fire if fire is not None else observation_fire(clock),
    )
    return result.model_copy(update={"travel_mode": command.travel_mode})


def _evaluate_route(
    command: RouteRequest, clock: StoredRoadClock, margin_s: float, attach_m: float, walking: WalkingRules,
    fire: FireArea | None,
) -> RouteFound | RouteUnavailable:
    snapshot = clock.snapshot
    synthetic = snapshot.inputs.scenario_type == "synthetic"
    warnings = route_warnings(
        margin_s, synthetic=synthetic, historical=snapshot.inputs.scenario_type == "historical",
        current=snapshot.inputs.scenario_type == "current", travel_mode=command.travel_mode,
    )

    attachment: dict[str, float] = {}
    origin_risk: tuple[RouteRiskReason, ...] = ()

    def insufficient(reason: str, code: RiskCode = "insufficient_data") -> RouteUnavailable:
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="insufficient_data", reason=reason, warnings=warnings, **attachment,
            risk=route_risk((risk_reason(code, "caution", reason), *origin_risk)),
        )

    departure, subsecond, departure_s = route_departure(command.departure_time, clock.reference_time)
    if not 0 <= departure_s <= clock.horizon_s:
        return insufficient("Departure is outside the published forecast horizon.", "outside_forecast")
    if not supports_mode(clock.graph, command.travel_mode):
        return insufficient(MODE_NOT_SUPPORTED, "mode_not_supported")

    resolved = resolve_origin(command, clock, departure_s, attach_m)
    if isinstance(resolved, str):
        return insufficient(resolved, "insufficient_data" if resolved == UNMATCHED_ORIGIN else "origin_outside_road_network")
    origin, attached = resolved
    if attached is not None:
        warnings = (*warnings, attachment_warning(attached.distance_m))
        attachment["origin_attachment_m"] = round(attached.distance_m, 1)
        origin_risk = (attachment_risk(attached.distance_m),)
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

    def with_notes(notes: tuple[str, ...]) -> tuple[str, ...]:
        # Destination notes go before the origin attachment note, which stays last.
        if attached is None:
            return (*warnings, *notes)
        return (*warnings[:-1], *notes, warnings[-1])

    on_foot = command.travel_mode == "walking"
    safe_nodes: dict[str, float] = {}
    if on_foot and command.destination_id is None and fire is not None:
        all_safe = safe_points(clock, fire, walking.min_fire_m)
        if origin in all_safe:
            # The start is itself outside the modeled fire spread for the whole horizon and far enough from the fire:
            # say so instead of routing a few hundred metres to a neighbouring node.
            reason = already_safe_reason(all_safe[origin])
            return RouteUnavailable(
                forecast_id=clock.forecast_id, status="already_safe", warnings=warnings, **attachment, reason=reason,
                risk=route_risk((risk_reason("already_outside_fire", "info", reason), *origin_risk)),
            )
        safe_nodes = {node: fire_m for node, fire_m in all_safe.items() if node != origin}
    route, safety_notes, risks = _choose_route(
        command, clock, origin, goals, departure_s, margin_s, safe_nodes, walking.max_m if on_foot else None,
    )
    if route == "too_far":
        reason = walking_too_far_reason(walking.max_m)
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="no_route", warnings=warnings, **attachment, reason=reason,
            risk=route_risk((risk_reason("walking_too_far", "caution", reason), *origin_risk)),
        )
    if route == "insufficient_data" or (route == "no_route" and unmapped):
        return insufficient("The available coverage, destination attachment or forecast horizon does not resolve a route.")
    if route == "no_route":
        reason = "The known directed access and hazard restrictions rule out a route to the eligible destinations."
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="no_route", warnings=warnings, **attachment, reason=reason,
            risk=route_risk((risk_reason("no_route", "unsafe", reason), *origin_risk)),
        )
    if route == "destinations_at_risk":
        reason = (
            "Every reachable destination is predicted to be reached by the modeled fire less than "
            f"{FALLBACK_CLEARANCE_S / 60:g} min after arrival."
        )
        return RouteUnavailable(
            forecast_id=clock.forecast_id, status="no_route", warnings=with_notes(safety_notes), **attachment,
            reason=reason, risk=route_risk((risk_reason("no_safe_route", "unsafe", reason), *risks, *origin_risk)),
        )
    if snapshot.inputs.scenario_type == "current":
        detections = [
            item.geometry for item in snapshot.inputs.observations
            if item.observation_type == "active_fire" and item.observed_at <= clock.reference_time
        ]
        # The unevaluated access leg from the requested position counts too.
        path = (command.origin.coordinates, *route.coordinates) if attached is not None else route.coordinates
        closest = nearest_detection_m(path, detections)
        if closest is not None and closest < DETECTION_STANDOFF_M:
            safety_notes = (*safety_notes, (
                f"The route passes about {round(closest, -1):.0f} m from a satellite fire detection. The forecast "
                "starts from the detection point, so conditions next to it may be worse than modeled; keep away "
                "from it if another way is possible."
            ))
            risks = (*risks, risk_reason(
                "near_active_detection", "caution",
                f"The route passes about {round(closest, -1):.0f} m from a satellite fire detection.",
            ))
    node = route.destination_node
    if node in goals:
        destination = RouteDestination.model_validate(goals[node].model_dump())
    else:
        destination = safe_point_destination(clock, node, safe_nodes[node])
        risks = (*risks, risk_reason(
            "safe_point_destination", "info", "Destination is a safe point outside the modeled fire, not a named place.",
        ))
    warnings = with_notes(safety_notes)
    if snapshot.inputs.scenario_type in ("historical", "current") and node in goals:
        risks = (*risks, risk_reason(
            "unverified_destination", "info", "The destination is a real place not officially verified as safe or open.",
        ))
    risks = (*risks, *origin_risk)

    duration = ceil(route.duration_s)
    try:
        arrival = departure + timedelta(seconds=duration)
    except OverflowError:
        return insufficient("The arrival time cannot be represented by the public forecast clock.")
    gap = route.minimum_margin_s
    return RouteFound(
        forecast_id=clock.forecast_id, status="route_found", warnings=warnings, **attachment, risk=route_risk(risks),
        geometry=RouteLine(type="LineString", coordinates=route.coordinates),
        destination=destination, distance_m=route.distance_m, duration_s=duration,
        estimated_arrival_time=arrival.isoformat(timespec="seconds").removesuffix("+00:00") + subsecond + "Z",
        minimum_time_margin_s=_conservative_float(gap) if gap is not None else None,
        route_summary=summarize_route(
            clock, route.edge_ids, route.coordinates, destination.position.coordinates, fire,
        ),
    )
