# Galileo EWSS local demonstration

WHICH WAY is an experimental decision-support prototype. The backend encodes and decodes a restricted CAMF Issue 1.2 wildfire test profile. `validation.status: "valid"` confirms that the message fits this profile and its byte transport. It supplies no proof of origin, issuing authority, operational coverage, or delivery. All generated messages use type Test.

Source: Common Alert Message Format Specification. © European Union/Japan Cabinet Office, 2026. [CAMF Issue 1.2, March 2026](https://www.gsc-europa.eu/sites/default/files/sites/all/files/EWSS-CAMF_in_force.pdf)

## Supported profile and bit layout

Bit 0 is the most significant bit of the first octet. Fields follow Figure 2, §§3.1–3.7, and Annex C. The local API transports the 122-bit word left-aligned in 16 bytes with six zero low bits. Standard padded Base64 represents those bytes as 24 characters ending in `==`. The decoder checks the Base64 alphabet, spelling and both forms of padding. The six transport bits sit outside CAMF.

| Bits | Field | Value or rule |
| --- | --- | --- |
| 0–1 | A1 | `00` Test |
| 2–10 | A2 | `001101111` Japan, Annex C §2 |
| 11–15 | A3 | `00010`, from the published Japan test data |
| 16–22 | A4 | `0011011` forest fire, Annex C §4 |
| 23–24 | A5 | `00` unknown severity, Annex C §5 |
| 25 | A6 | `0` reference week, `1` next week |
| 26–39 | A7 | UTC minute of week plus one, from 1 through 10080 |
| 40–41 | A8 | `00` unknown, `01` under 6 h, `10` between 6 and 12 h, `11` between 12 and 24 h |
| 42 | A9 | `0` international library |
| 43–45 | A10 | `000` library version 1 |
| 46–50 | A11 List A | `00001`, IC-A-02, the immediate departure instruction |
| 51–55 | A11 List B | `00110`, IC-B-07, a fixed instruction to follow announcements from responders |
| 56–71 | A12 | Coarse latitude index, 16 bits |
| 72–88 | A13 | Coarse longitude index, 17 bits |
| 89–93 | A14 | Coarse semi-major-axis index |
| 94–98 | A15 | Coarse semi-minor-axis index |
| 99–104 | A16 | East-to-north azimuth index, modulo 180° |
| 105–106 | A17 | `00` B1, improved main ellipse |
| 107–109 | A18 / C1 | Latitude refinement |
| 110–112 | A18 / C2 | Longitude refinement |
| 113–115 | A18 / C3 | Semi-major-axis refinement |
| 116–118 | A18 / C4 | Semi-minor-axis refinement |
| 119–121 | A18 reserved | Zero-filled |

CAMF §3.1.3 assigns provider lists by country or region. The generic A3 table on page 54 supplies no universal test-provider assignment. The implementation reproduces the A2/A3 pair from the Japan Cabinet Office's published QZSS DCX test data. The source labels that slot FDMA. The bit values are fixture metadata and do not attribute WHICH WAY messages to FDMA. The fixed A2 is independent of the example coordinates and of the browser incident. This demonstration does not perform the country/ellipse intersection used for receiver notification in §2.3.1. The international instruction pair is defined by CAMF Annex C §11. It is a separate profile choice from the country/provider example. [Japan Cabinet Office QZSS test data, March 2026](https://qzss.go.jp/technical/dod/dc-report/rnhmsi0000003kh5-att/dcx_test_data_details_202603.pdf) · [Japan Cabinet Office QZSS test data, June 2024, page 10](https://qzss.go.jp/info/information/rnhmsi0000003ltx-att/dcx_test_data_details_202406.pdf#page=10)

## Quantization and validation

- **Centre, §§3.6.1–3.6.2 and §§3.7.1.1–3.7.1.2.** On an axis with signed limit `M` and coarse maximum index `N`, the refined position is `−M + (8k + c) × 2M / (8N)`. Use `(M,N) = (90,65535)` for latitude and `(180,131071)` for longitude. The longitude formula, heading of its table, and the 49-bit target-area allocation in Figure 2 identify A13 as 17 bits. The introductory sentence in §3.6.2 gives 16 bits. Encode to the nearest refined index, with a tie going to the higher index. A refinement beyond either positive coordinate limit is invalid. The API presents the centre in longitude, latitude order to six decimal places.
- **Semi-axes, §§3.6.3–3.6.4 and §§3.7.1.3–3.7.1.4.** The 32 coarse lengths are logarithmically spaced between `Lmin = 6378137 × π / (65535 × √2)` metres and 2500 km. Use the formula for `Lmin` before rounding, which reproduces the coarse values in Annex C. For a coarse length `L(k)`, refinement `c` subtracts `c/8` of the gap to `L(k−1)`, with zero as the predecessor of `L(0)`. Encode the nearest refined length in metres, with a tie going to the larger value. The smallest code represents approximately 27.025 m. The encoder accepts the API's whole-metre representation of that endpoint, 27 m. The axes must be ordered on input and in the wire result. Decoded axes are shown to the nearest metre.
- **Orientation, §3.6.5.** The grid is `−90° + i × 2.8125°`. Encode the nearest direction modulo 180°, with a tie going to the higher cyclic index. Values just below +90° can decode to −90°. The API accepts azimuths in `[−90°,90°)`.
- **Time, §3.3.1.** Weeks start Monday at 00:00 UTC. Encode whole-minute onsets in the UTC calendar week containing `reference_time` or the week immediately after it. The decoded time is anchored by the same reference week, including across year boundaries. A7 code zero and codes above 10080 are rejected.
- **Duration, §3.3.2.** The three known bands are open at 6, 12 and 24 hours. Whole seconds in `(0,21600)`, `(21600,43200)`, or `(43200,86400)` are representable. Encode rejects exact boundaries. A received code zero decodes to `unknown`. The original seconds cannot be recovered.

Encode returns warnings for duration-band conversion and any changed geometry. The profile rejects other types, country/provider values, hazards, severity or instruction profiles, B2–B4, and nonzero reserved bits. Decode validates a supplied message against the supported profile, without authenticating it or validating that its stated reference week is the intended one. Both endpoints use the canonical HTTP 422 error object for invalid inputs. Both require `specification_version: "1.2"` and `demonstration_only: true`.

## REST examples

`POST /api/alerts/encode`

```json
{
  "specification_version": "1.2",
  "demonstration_only": true,
  "reference_time": "2026-11-27T12:00:00Z",
  "alert": {
    "hazard_type": "wildfire",
    "recommended_action": "evacuate",
    "onset_time": "2026-11-27T12:15:00Z",
    "duration_s": 1800,
    "area": {
      "center": {"type": "Point", "coordinates": [24.018, 49.026]},
      "semi_major_axis_m": 1000,
      "semi_minor_axis_m": 750,
      "azimuth_deg": 0
    }
  }
}
```

```json
{
  "specification_version": "1.2",
  "demonstration_only": true,
  "encoded_message": "DeI2GWBAJsW5kRQYsAD+AA==",
  "validation": {
    "status": "valid",
    "warnings": [
      "Local CAMF Test. The country and provider bits reproduce a published Japan test fixture. WHICH WAY supplies no official warning or proof of origin.",
      "CAMF stores a duration band. The original duration in seconds is unavailable after decoding.",
      "The ellipse centre was quantized to the refined CAMF coordinate grid.",
      "The ellipse semi-axes were quantized to the refined CAMF codebook."
    ]
  }
}
```

`POST /api/alerts/decode`

```json
{
  "specification_version": "1.2",
  "demonstration_only": true,
  "reference_time": "2026-11-27T12:00:00Z",
  "encoded_message": "DeI2GWBAJsW5kRQYsAD+AA=="
}
```

```json
{
  "specification_version": "1.2",
  "demonstration_only": true,
  "alert": {
    "hazard_type": "wildfire",
    "recommended_action": "evacuate",
    "onset_time": "2026-11-27T12:15:00Z",
    "duration_band": "under_6_hours",
    "area": {
      "center": {"type": "Point", "coordinates": [24.018013, 49.025864]},
      "semi_major_axis_m": 1021,
      "semi_minor_axis_m": 755,
      "azimuth_deg": 0
    }
  },
  "validation": {
    "status": "valid",
    "warnings": [
      "Local CAMF Test. The country and provider bits reproduce a published Japan test fixture. WHICH WAY supplies no official warning or proof of origin.",
      "Decoded geometry has CAMF quantization. The onset is relative to the supplied reference week."
    ]
  }
}
```

## Browser demonstration

Use the two same-origin POSTs from an API client or the browser console on the Operator page. Display the decoded `alert` and its warnings from the second response. Create or select a synthetic incident separately, then open `/citizen?incident_id=<incident_id>`. A QR code can carry that same URL. The URL, incident ID and decoded JSON pass through the browser workflow independently of the CAMF bits. The current Vue Citizen route opens with the query string and renders its existing interface. Incident lookup and alert rendering in that interface require frontend integration.

For a console demonstration, assign the encode request JSON above to `encodeRequest` and run these same-origin calls.

```js
async function postDemo(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error.message);
  return data;
}

const {alert, ...profile} = encodeRequest;
const {encoded_message} = await postDemo("/api/alerts/encode", encodeRequest);
const decoded = await postDemo("/api/alerts/decode", {...profile, encoded_message});
console.log(decoded.alert, decoded.validation.warnings);

const {incident_id} = await postDemo("/api/incidents", {scenario_id: "scenario_demo_01"});
const citizenUrl = "/citizen?" + new URLSearchParams({incident_id});
console.log(citizenUrl);
```

The demo handles local API bytes only. Satellite encapsulation, broadcasts, GNSS reception, geofenced notification and authentication are outside this profile. The two requests are stateless and publish no files or messages.

## Reproducible verification

Run `python -m pytest tests/test_camf.py tests/test_alerts_api.py` from the backend. Independent controls use fixed hexadecimal words assembled from the published field widths, table entries, and refinement codes. They cover both coordinate and axis limits, a nonzero B1 refinement across the UTC year transition, and the unknown-duration decode code. Additional tests mutate named bit offsets, distinguish binary and Base64 padding, and verify live FastAPI responses against both canonical and generated OpenAPI.
