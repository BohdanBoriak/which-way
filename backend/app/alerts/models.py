"""FastAPI message models for the canonical local EWSS endpoints."""

from datetime import datetime
import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema, field_validator

from app.alerts.camf import DecodedAlert, DurationBand, Ellipse
from app.forecasts.models import RequestTime
from app.geodata.models import Latitude, Longitude, Point, Text


MINUTE_PATTERN = r"T[0-9]{2}:[0-9]{2}:00Z$"


def _exact_minute(value: object) -> object:
    if not isinstance(value, datetime) and (not isinstance(value, str) or not re.search(MINUTE_PATTERN, value)):
        raise ValueError("Use an RFC 3339 UTC timestamp on a whole minute.")
    return value


OnsetTime = Annotated[
    RequestTime, BeforeValidator(_exact_minute),
    WithJsonSchema({"type": "string", "format": "date-time", "pattern": MINUTE_PATTERN}),
]
AxisMetres = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Azimuth = Annotated[float, Field(strict=True, ge=-90, lt=90, allow_inf_nan=False)]
DurationSeconds = Annotated[
    int, Field(strict=True, ge=1, lt=86400, json_schema_extra={"not": {"enum": [21600, 43200]}}),
]
Base64Message = Annotated[str, Field(strict=True, min_length=1, json_schema_extra={"contentEncoding": "base64"})]


class AlertCentre(Point):
    coordinates: tuple[Annotated[Longitude, Field(strict=True)], Annotated[Latitude, Field(strict=True)]]


class AlertEllipse(BaseModel, extra="forbid"):
    center: AlertCentre
    semi_major_axis_m: AxisMetres
    semi_minor_axis_m: AxisMetres
    azimuth_deg: Azimuth

    def to_ellipse(self) -> Ellipse:
        longitude, latitude = self.center.coordinates
        return Ellipse(longitude, latitude, self.semi_major_axis_m, self.semi_minor_axis_m, self.azimuth_deg)


class AlertFields(BaseModel, extra="forbid"):
    hazard_type: Literal["wildfire"]
    area: AlertEllipse
    onset_time: OnsetTime
    recommended_action: Literal["evacuate"]


class AlertToEncode(AlertFields):
    duration_s: DurationSeconds


class AlertFromPayload(AlertFields):
    duration_band: DurationBand

    @classmethod
    def from_decoded(cls, decoded: DecodedAlert) -> "AlertFromPayload":
        area = decoded.area
        return cls(
            hazard_type="wildfire", recommended_action="evacuate",
            onset_time=decoded.onset_time, duration_band=decoded.duration_band,
            area=AlertEllipse(
                center=AlertCentre(type="Point", coordinates=(round(area.longitude, 6), round(area.latitude, 6))),
                semi_major_axis_m=round(area.semi_major_axis_m), semi_minor_axis_m=round(area.semi_minor_axis_m),
                azimuth_deg=round(area.azimuth_deg, 5),
            ),
        )


class AlertDemonstration(BaseModel, extra="forbid"):
    specification_version: Literal["1.2"]
    demonstration_only: Literal[True]

    @field_validator("demonstration_only", mode="before")
    @classmethod
    def require_true(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Only local demonstration alerts are supported.")
        return value


class EncodeAlertRequest(AlertDemonstration):
    alert: AlertToEncode
    reference_time: RequestTime


class DecodeAlertRequest(AlertDemonstration):
    encoded_message: Base64Message
    reference_time: RequestTime


class AlertValidation(BaseModel):
    status: Literal["valid"]
    warnings: tuple[Text, ...]


class EncodeAlertResult(AlertDemonstration):
    encoded_message: Base64Message
    validation: AlertValidation


class DecodeAlertResult(AlertDemonstration):
    alert: AlertFromPayload
    validation: AlertValidation
