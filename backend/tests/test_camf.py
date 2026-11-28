from base64 import b64decode, b64encode
from datetime import UTC, datetime, timedelta, timezone
from math import isclose

import pytest

from app.alerts.camf import CamfError, Ellipse, decode_alert, encode_alert


# Independent MSB-first vectors assembled from Figure 2 and Annex C of CAMF Issue 1.2.
# A1/A2/A3/A4/A5 are 0/111/2/27/0. A9/A10/A11 are 0/0/(1,6).
# A2/A3 are the pair in the official March 2026 Japanese QZSS DCX test-data tables.
# The first vector uses both negative endpoints and C3/C4 = 7. The second uses
# A12=32767/C1=4 and A13=65535/C2=4, A14=1/C3=0 and A15=0/C4=4.
# The third uses both positive endpoints, the maximum axes and minute 10080.
MINIMUM = "0de23600014026000000000000007e00"
REFINED = "0de236400380267fff7fff841f920800"
MAXIMUM = "0de2362760c026fffffffffff0000000"
UNKNOWN_DURATION = "0de236400300267fff7fff841f920800"
MONDAY = datetime(2026, 11, 23, tzinfo=UTC)
NEW_YEAR_EVE = datetime(2023, 12, 31, 23, 59, 59, tzinfo=UTC)
NEW_YEAR_ONSET = datetime(2024, 1, 1, 0, 2, tzinfo=UTC)
DEFAULT_ELLIPSE = Ellipse(24.018, 49.026, 1000, 750, 0)


def b64(hexadecimal):
    return b64encode(bytes.fromhex(hexadecimal)).decode("ascii")


@pytest.mark.parametrize(("hexadecimal", "area", "onset", "duration", "reference", "band"), [
    (MINIMUM, Ellipse(-180, -90, 27, 27, -90), MONDAY, 1, MONDAY, "under_6_hours"),
    (REFINED, Ellipse(0, 0, 292, 108, 87.1875), NEW_YEAR_ONSET, 21601, NEW_YEAR_EVE, "between_6_and_12_hours"),
    (MAXIMUM, Ellipse(180, 90, 2500000, 2500000, 0), MONDAY + timedelta(minutes=10079),
     86399, MONDAY, "between_12_and_24_hours"),
])
def test_independent_control_vectors(hexadecimal, area, onset, duration, reference, band):
    encoded = encode_alert(area, onset, duration, reference)
    assert b64decode(encoded.encoded_message).hex() == hexadecimal
    decoded = decode_alert(b64(hexadecimal), reference)
    assert decoded.onset_time == onset and decoded.duration_band == band
    assert (decoded.area.longitude, decoded.area.latitude, decoded.area.azimuth_deg) == (
        area.longitude, area.latitude, area.azimuth_deg,
    )
    assert round(decoded.area.semi_major_axis_m) == area.semi_major_axis_m
    assert round(decoded.area.semi_minor_axis_m) == area.semi_minor_axis_m


def test_independent_unknown_duration_and_reference_week_context():
    decoded = decode_alert(b64(UNKNOWN_DURATION), NEW_YEAR_EVE)
    assert decoded.duration_band == "unknown" and decoded.onset_time == NEW_YEAR_ONSET
    next_reference = NEW_YEAR_EVE + timedelta(seconds=1)
    assert decode_alert(b64(UNKNOWN_DURATION), next_reference).onset_time == NEW_YEAR_ONSET + timedelta(weeks=1)


def test_refined_geometry_respects_quantization_and_circular_azimuth():
    area = Ellipse(24.018, 49.026, 1000, 750, 89.5)
    encoded = encode_alert(area, MONDAY, 1800, MONDAY)
    assert len(encoded.encoded_message) == 24 and encoded.encoded_message.endswith("==")
    assert b64decode(encoded.encoded_message)[-1] & 63 == 0
    result = decode_alert(encoded.encoded_message, MONDAY)
    assert abs(result.area.latitude - area.latitude) <= (180 / 65535 / 8) / 2
    assert abs(result.area.longitude - area.longitude) <= (360 / 131071 / 8) / 2
    assert isclose(result.area.semi_major_axis_m, 1020.7204, abs_tol=0.0001)
    assert isclose(result.area.semi_minor_axis_m, 754.8133, abs_tol=0.0001)
    assert result.area.azimuth_deg == -90
    assert all(any(name in warning for warning in encoded.warnings) for name in ("centre", "semi-axes", "azimuth", "band"))
    assert encode_alert(result.area, MONDAY, 1800, MONDAY).encoded_message == encoded.encoded_message


@pytest.mark.parametrize(("duration", "band"), [
    (1, "under_6_hours"), (21599, "under_6_hours"),
    (21601, "between_6_and_12_hours"), (43199, "between_6_and_12_hours"),
    (43201, "between_12_and_24_hours"), (86399, "between_12_and_24_hours"),
])
def test_duration_band_open_boundaries(duration, band):
    encoded = encode_alert(DEFAULT_ELLIPSE, MONDAY, duration, MONDAY)
    assert decode_alert(encoded.encoded_message, MONDAY).duration_band == band


@pytest.mark.parametrize("duration", [0, 21600, 43200, 86400, -1, 1.5, True])
def test_unrepresentable_durations(duration):
    with pytest.raises(CamfError):
        encode_alert(DEFAULT_ELLIPSE, MONDAY, duration, MONDAY)


@pytest.mark.parametrize("area", [
    Ellipse(-180.01, 0, 100, 100, 0), Ellipse(180.01, 0, 100, 100, 0),
    Ellipse(0, -90.01, 100, 100, 0), Ellipse(0, 90.01, 100, 100, 0),
    Ellipse(0, 0, 26.9, 26.9, 0), Ellipse(0, 0, 2500001, 100, 0), Ellipse(0, 0, 100, 101, 0),
    Ellipse(0, 0, 100, 100, 90), Ellipse(0, 0, 100, 100, -90.01), Ellipse(0, 0, 100, 100, float("nan")),
    Ellipse(float("inf"), 0, 100, 100, 0),
])
def test_unrepresentable_ellipses(area):
    with pytest.raises(CamfError):
        encode_alert(area, MONDAY, 60, MONDAY)


@pytest.mark.parametrize("onset", [
    MONDAY - timedelta(minutes=1), MONDAY + timedelta(weeks=2), MONDAY + timedelta(seconds=1),
    MONDAY + timedelta(microseconds=1), MONDAY.replace(tzinfo=None),
    MONDAY.replace(tzinfo=timezone(timedelta(hours=1))),
])
def test_unrepresentable_onset(onset):
    with pytest.raises(CamfError):
        encode_alert(DEFAULT_ELLIPSE, onset, 60, MONDAY)


@pytest.mark.parametrize("message", [
    "", "AA==", "!" * 22 + "==", "é" * 22 + "==", b64(MINIMUM)[:-2],
    b64(MINIMUM)[:-3] + "B==", b64(MINIMUM).replace("A", " ", 1), b64("00" * 17), b64(MINIMUM[:-2] + "01"),
])
def test_invalid_base64_length_or_padding(message):
    with pytest.raises(CamfError):
        decode_alert(message, MONDAY)


def with_field(hexadecimal, start, width, value):
    source = f"{int(hexadecimal, 16):0128b}"
    modified = source[:start] + f"{value:0{width}b}" + source[start + width:]
    return b64encode(int(modified, 2).to_bytes(16, "big")).decode("ascii")


@pytest.mark.parametrize(("vector", "offset", "width", "value"), [
    (REFINED, 0, 2, 1), (REFINED, 0, 2, 2), (REFINED, 0, 2, 3),  # A1 real/update/clear
    (REFINED, 2, 9, 511), (REFINED, 2, 9, 231), (REFINED, 11, 5, 31),  # A2 and A3
    (REFINED, 16, 7, 127), (REFINED, 16, 7, 113), (REFINED, 23, 2, 1),  # A4 and A5
    (REFINED, 26, 14, 0), (REFINED, 26, 14, 10081),  # A7 not-used and reserved
    (REFINED, 42, 1, 1), (REFINED, 43, 3, 1),  # A9 and A10
    (REFINED, 46, 5, 0), (REFINED, 51, 5, 29),  # A11 List A/B reserved codes
    (REFINED, 105, 2, 1), (REFINED, 105, 2, 2), (REFINED, 105, 2, 3),  # A17
    (MAXIMUM, 107, 3, 1), (MAXIMUM, 110, 3, 1),  # C1/C2 invalid beyond positive coordinate endpoint
    (MAXIMUM, 113, 3, 1), (REFINED, 119, 3, 1),  # C3 axes reversed, B1 reserved tail
])
def test_reserved_or_unsupported_camf_fields(vector, offset, width, value):
    with pytest.raises(CamfError):
        decode_alert(with_field(vector, offset, width, value), NEW_YEAR_EVE)


def test_decoder_rejects_calendar_overflow_and_naive_reference():
    with pytest.raises(CamfError, match="calendar"):
        decode_alert(b64(REFINED), datetime(9999, 12, 31, tzinfo=UTC))
    with pytest.raises(CamfError, match="UTC"):
        decode_alert(b64(REFINED), MONDAY.replace(tzinfo=None))
