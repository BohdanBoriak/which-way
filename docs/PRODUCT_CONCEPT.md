# WHICH WAY — Human-Centered Evacuation Intelligence

*From satellite data to human action.*

During a wildfire, a road can remain open at the start of a journey and become unusable before someone finishes traversing it. Operators need to know where evacuation options are disappearing. People receiving a warning need one clear next action they can take under stress. WHICH WAY is an experimental decision-support prototype for the 12th CASSINI Hackathon.

## Product approach

- **Mathematical intelligence.** Turn Copernicus observations into a modeled hazard arrival field, estimate when roads become affected, then evaluate whether a complete trip fits within those constraints. Show the operator where the network loses evacuation access and what evidence drove the result.
- **Zero-install accessibility.** The citizen journey starts from a browser link or QR code and requires no app installation or account. Request location only when needed and offer a manual alternative. Browser and delivery requirements for a deployment are separate integration decisions.
- **Human-centered guidance.** Put the immediate action first. Calm Mode reduces competing information, uses short instructions, and keeps essential help and uncertainty information visible. Test comprehension and usability with participants.

## Interfaces

The **Operator Interface** is map-first. Operators inspect source freshness, select the incident and forecast, compare the road network and forecast layers, and review route alternatives and evacuation deadlines. A modeled deadline helps the operator prioritize areas and interpret network deterioration.

The **Citizen Interface** is action-first. It shows the most important relevant action, the source and freshness of the information, and a simple way to get help. A map provides optional orientation. Text instructions remain available when the basemap fails. The interface distinguishes official authority information, model recommendations, and demonstrations.

## Space data and warning handoff

Copernicus products provide source observations with acquisition and availability timestamps. A forecast treats active flames, thermal anomalies, and accumulated burned areas as different evidence. The Galileo EWSS demonstration uses CAMF Issue 1.2 and connects a simulated warning to the browser journey through a demonstration link or QR code. The link is a separate demo handoff that works with the existing web application.

Potential future operating-system integration could use supported system interfaces or warning surfaces after platform and authority review. The near-term distribution path is the zero-install website and a link distributed by an authorized organization.

## Adoption model

- **B2G.** Civil protection bodies and local authorities could adopt the operator workflow and use their existing channels to direct people to the public interface.
- **B2B2C.** Infrastructure operators, employers, or communications providers could make the citizen flow available to their communities while official authorities retain responsibility for emergency warnings.

## MVP demonstration

1. Open the operator interface, select a scenario with known provenance, and create an incident. Use an eligible Copernicus scenario when the data cutoff can be verified. Use the explicitly synthetic exercise for reproducible integration and model tests.
2. Build a wildfire forecast and show how the resulting Road Clock changes the set of admissible routes. Compare fastest, static, and adaptive results, then map the modeled latest departure times for operator review.
3. Encode and decode a demo warning locally. Open the zero-install citizen journey through its demonstration link, supply a location, and view a driving action in Calm Mode.
4. Show how the UI handles a forecast update, a route invalidation, an unavailable route, and missing coverage. Display public help information and the authority source throughout.

The MVP is scoped to wildfire and driving. The [MVP scope](MVP_SCOPE.md) defines the delivery sequence and optional work.
