# Hackathon MVP scope

Deadline is Sunday, November 29, 2026, at 12:00 Europe/Kyiv.

WHICH WAY is an experimental decision-support prototype. The demo must identify limitations and distinguish real observations, model outputs, and synthetic scenarios.

## Required MVP

- Verified Copernicus observations for the real-data demonstration. Check the cutoff before using historical observations and label synthetic exercises.
- A computed wildfire spread forecast and Road Clock.
- Adaptive driving routing with `route_found`, `no_route`, and `insufficient_data`.
- Evacuation Deadline Map and fastest, static, and adaptive route comparisons.
- Map-first Operator Interface and action-first Citizen Interface with Calm Mode.
- Zero-install browser access and a local Galileo EWSS demonstration.
- End-to-end demonstration, reproducible mathematical validation, and UX validation.

## Time permitting

- Critical Road Identification and Evacuation Resilience Index after core routing.
- Evacuation Stress Test, ensemble forecasting, SOS, voice guidance, and offline features.
- Forecast updates using additional observations and CAP 1.2 export.

## Out of scope

- Hazards beyond wildfire, native mobile applications, and a full SDK.
- Emergency vehicle fleet optimization.
- AI chatbot.
- Full production authentication platform.
- Microservices.
- Actual emergency alert transmission.

## Implementation sequence

| Iteration | Deliverable |
| --- | --- |
| WW-01.1A | Human-Centered Architecture Revision |
| WW-01.1B | Pipeline Orchestrator & Engine Contracts |
| WW-02.1 | Detection Engine |
| WW-02.2 | Forecast Engine |
| WW-03 | Road Clock |
| WW-04.1 | Adaptive Routing |
| WW-04.2 | Evacuation Network Analytics |
| WW-05 | Galileo EWSS & Alert Integration |
| WW-06 | SOS, optional |
| WW-07 | Integration |
| WW-08 | Mathematical & UX Validation |
| WW-09 | Release |

Frontend and design run in parallel. Unlocking the historical EMSR435 input remains a priority. Use `scenario_demo_01` for deterministic integration while its source availability and wind coverage are verified. [Geospatial inputs](GEODATA.md)
