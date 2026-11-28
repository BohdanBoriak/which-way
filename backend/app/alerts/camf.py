"""CAMF Issue 1.2, restricted to the documented local wildfire test profile."""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from math import floor, isfinite, pi, sqrt
from typing import Literal


DurationBand = Literal["unknown", "under_6_hours", "between_6_and_12_hours", "between_12_and_24_hours"]
DURATION_BANDS: tuple[DurationBand, ...] = (
    "unknown", "under_6_hours", "between_6_and_12_hours", "between_12_and_24_hours",
)

DEMO_WARNING = (
    "Local CAMF Test. The country and provider bits reproduce a published Japan test fixture. "
    "WHICH WAY supplies no official warning or proof of origin."
)

# Figure 2, sections 3.1–3.7 and Annex C. Dict order is the wire order, most significant first.
FIELD_WIDTHS = {
    "message_type": 2, "country": 9, "provider": 5, "hazard": 7, "severity": 2,
    "week": 1, "minute": 14, "duration": 2, "library": 1, "library_version": 3,
    "instruction_a": 5, "instruction_b": 5, "latitude": 16, "longitude": 17,
    "major": 5, "minor": 5, "azimuth": 6, "setting": 2,
    "latitude_refinement": 3, "longitude_refinement": 3, "major_refinement": 3, "minor_refinement": 3,
    "reserved": 3,
}
DEMO_FIELDS = {
    "message_type": 0, "country": 111, "provider": 2, "hazard": 27, "severity": 0,
    "library": 0, "library_version": 0, "instruction_a": 1, "instruction_b": 6,
    "setting": 0, "reserved": 0,
}
PAYLOAD_BITS = 122
TRANSPORT_BYTES = 16
TRANSPORT_PADDING = 8 * TRANSPORT_BYTES - PAYLOAD_BITS
MINUTES_PER_WEEK = 7 * 24 * 60
LATITUDE_STEPS = (2**16 - 1) * 8
LONGITUDE_STEPS = (2**17 - 1) * 8
AZIMUTH_STEP = 180 / 64
COARSE_AXIS_MIN_M = 6_378_137 * pi / (2**16 - 1) / sqrt(2)
AXIS_MAX_M = 2_500_000
COARSE_AXES = tuple(COARSE_AXIS_MIN_M * (AXIS_MAX_M / COARSE_AXIS_MIN_M) ** (code / 31) for code in range(31))
COARSE_AXES += (AXIS_MAX_M,)


class CamfError(ValueError):
    """A payload or input lies outside the supported CAMF test profile."""


@dataclass(frozen=True)
class Ellipse:
    longitude: float
    latitude: float
    semi_major_axis_m: float
    semi_minor_axis_m: float
    azimuth_deg: float


@dataclass(frozen=True)
class EncodedAlert:
    encoded_message: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class DecodedAlert:
    area: Ellipse
    onset_time: datetime
    duration_band: DurationBand


def _axis_length(coarse: int, fine: int) -> float:
    upper = COARSE_AXES[coarse]
    lower = COARSE_AXES[coarse - 1] if coarse else 0
    return upper - (upper - lower) * (fine / 8)


AXES = tuple(_axis_length(coarse, fine) for coarse in range(32) for fine in range(7, -1, -1))
MIN_REPORTED_AXIS_M = round(AXES[0])


def _encode_axis(value_m: float) -> tuple[int, int]:
    if not isfinite(value_m) or not MIN_REPORTED_AXIS_M <= value_m <= AXIS_MAX_M:
        raise CamfError("The semi-axes must be within the supported CAMF range of 27 to 2500000 metres.")
    index = bisect_left(AXES, value_m)
    if index > 0 and value_m - AXES[index - 1] < AXES[index] - value_m:
        index -= 1
    coarse, position = divmod(index, 8)
    return coarse, 7 - position


def _encode_coordinate(value: float, limit: int, steps: int) -> tuple[int, int]:
    if not isfinite(value) or not -limit <= value <= limit:
        raise CamfError("The ellipse centre must use valid WGS84 longitude and latitude.")
    index = floor((Fraction(value) + limit) * steps / (2 * limit) + Fraction(1, 2))
    return divmod(index, 8)


def _decode_coordinate(coarse: int, fine: int, limit: int, steps: int) -> float:
    index = coarse * 8 + fine
    if index > steps:
        raise CamfError("The refined ellipse centre is outside WGS84 coordinate bounds.")
    return -limit + index * (2 * limit) / steps


def _area_fields(area: Ellipse) -> dict[str, int]:
    if not -90 <= area.azimuth_deg < 90:
        raise CamfError("The ellipse azimuth must be at least -90 and below 90 degrees.")
    major, major_fine = _encode_axis(area.semi_major_axis_m)
    minor, minor_fine = _encode_axis(area.semi_minor_axis_m)
    if area.semi_major_axis_m < area.semi_minor_axis_m:
        raise CamfError("The semi-major axis must be at least as long as the semi-minor axis.")
    latitude, latitude_fine = _encode_coordinate(area.latitude, 90, LATITUDE_STEPS)
    longitude, longitude_fine = _encode_coordinate(area.longitude, 180, LONGITUDE_STEPS)
    return {
        "latitude": latitude, "longitude": longitude, "major": major, "minor": minor,
        "azimuth": floor((Fraction(area.azimuth_deg) + 90) / Fraction(AZIMUTH_STEP) + Fraction(1, 2)) % 64,
        "latitude_refinement": latitude_fine, "longitude_refinement": longitude_fine,
        "major_refinement": major_fine, "minor_refinement": minor_fine,
    }


def _area_from_fields(fields: dict[str, int]) -> Ellipse:
    latitude = _decode_coordinate(fields["latitude"], fields["latitude_refinement"], 90, LATITUDE_STEPS)
    longitude = _decode_coordinate(fields["longitude"], fields["longitude_refinement"], 180, LONGITUDE_STEPS)
    major = _axis_length(fields["major"], fields["major_refinement"])
    minor = _axis_length(fields["minor"], fields["minor_refinement"])
    if major < minor:
        raise CamfError("The encoded semi-major axis is shorter than the semi-minor axis.")
    return Ellipse(longitude, latitude, major, minor, -90 + fields["azimuth"] * AZIMUTH_STEP)


def _monday(reference_time: datetime) -> datetime:
    if reference_time.utcoffset() != timedelta(0):
        raise CamfError("The reference time must use UTC.")
    utc_time = reference_time.astimezone(UTC)
    return utc_time.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=utc_time.weekday())


def _encode_onset(onset_time: datetime, reference_time: datetime) -> tuple[int, int]:
    if onset_time.utcoffset() != timedelta(0) or onset_time.second or onset_time.microsecond:
        raise CamfError("The onset must be on a UTC minute boundary.")
    elapsed = (onset_time.astimezone(UTC) - _monday(reference_time)) // timedelta(minutes=1)
    week, minute = divmod(elapsed, MINUTES_PER_WEEK)
    if week not in (0, 1):
        raise CamfError("The onset must fall in the reference UTC week or the following week.")
    return week, minute + 1


def _encode_duration(duration_s: int) -> int:
    if type(duration_s) is not int or not 0 < duration_s < 86_400 or duration_s in (21_600, 43_200):
        raise CamfError("The requested duration does not belong to a supported CAMF duration band.")
    if duration_s < 21_600:
        return 1
    return 2 if duration_s < 43_200 else 3


def _pack(fields: dict[str, int]) -> str:
    payload = 0
    for field, width in FIELD_WIDTHS.items():
        payload = (payload << width) | fields[field]
    return b64encode((payload << TRANSPORT_PADDING).to_bytes(TRANSPORT_BYTES, "big")).decode("ascii")


def _unpack(message: str) -> dict[str, int]:
    if len(message) != 24:
        raise CamfError("The Base64 transport must contain exactly 16 bytes.")
    try:
        data = b64decode(message, validate=True)
    except (ValueError, Base64Error) as error:
        raise CamfError("The message is not standard Base64.") from error
    if len(data) != TRANSPORT_BYTES or b64encode(data).decode("ascii") != message:
        raise CamfError("The message must use canonical padded Base64.")
    transport = int.from_bytes(data, "big")
    if transport & ((1 << TRANSPORT_PADDING) - 1):
        raise CamfError("The six CAMF transport padding bits must be zero.")
    payload = transport >> TRANSPORT_PADDING
    fields = {}
    for field, width in reversed(FIELD_WIDTHS.items()):
        fields[field] = payload & ((1 << width) - 1)
        payload >>= width
    return fields


def encode_alert(area: Ellipse, onset_time: datetime, duration_s: int, reference_time: datetime) -> EncodedAlert:
    week, minute = _encode_onset(onset_time, reference_time)
    duration = _encode_duration(duration_s)
    fields = _area_fields(area)
    quantized = _area_from_fields(fields)
    warnings = [DEMO_WARNING, "CAMF stores a duration band. The original duration in seconds is unavailable after decoding."]
    if (area.longitude, area.latitude) != (quantized.longitude, quantized.latitude):
        warnings.append("The ellipse centre was quantized to the refined CAMF coordinate grid.")
    if (area.semi_major_axis_m, area.semi_minor_axis_m) != (quantized.semi_major_axis_m, quantized.semi_minor_axis_m):
        warnings.append("The ellipse semi-axes were quantized to the refined CAMF codebook.")
    if area.azimuth_deg != quantized.azimuth_deg:
        warnings.append("The ellipse azimuth was quantized to the CAMF angle grid modulo 180 degrees.")
    message = _pack({**DEMO_FIELDS, **fields, "week": week, "minute": minute, "duration": duration})
    return EncodedAlert(message, tuple(warnings))


def decode_alert(message: str, reference_time: datetime) -> DecodedAlert:
    fields = _unpack(message)
    if any(fields[key] != value for key, value in DEMO_FIELDS.items()):
        raise CamfError("The payload uses a reserved or unsupported CAMF test profile value.")
    if not 1 <= fields["minute"] <= MINUTES_PER_WEEK:
        raise CamfError("The onset minute code is unassigned.")
    try:
        onset = _monday(reference_time) + timedelta(weeks=fields["week"], minutes=fields["minute"] - 1)
    except OverflowError as error:
        raise CamfError("The encoded onset is outside the supported calendar range.") from error
    return DecodedAlert(_area_from_fields(fields), onset, DURATION_BANDS[fields["duration"]])
