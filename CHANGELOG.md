# Changelog

## v0.1.0 — Demonstration release candidate notes

WHICH WAY explores wildfire evacuation decision support using the synthetic `scenario_demo_01` for CASSINI Hackathon. Final release depends on approved frontend integration, combined acceptance and independent review.

- The backend supports incident creation, wildfire arrival forecasts, Road Clock and time-constrained Adaptive Routing with explicit unavailable states.
- Manifest 1.0 stays the default. The coordinated Manifest 1.1 preview adds the Evacuation Deadline Map and optional Operator comparisons of Fastest, Static and Adaptive routing. Published forecasts remain pinned.
- Galileo EWSS CAMF Issue 1.2 demonstration messages can be encoded and decoded locally. The Citizen URL is separate from the warning payload.
- The candidate adds release Compose, external HTTPS configuration, Operator access controls, persistent storage and SQLite and artifact checkpoints.

Historical EMSR435 validation is incomplete. Physical accuracy, operational evacuation safety and Calm Mode usability with real users remain unverified. SOS, terrain analysis, data assimilation, ensemble forecasting, Critical Road Identification, Evacuation Resilience Index, new external integrations and real emergency transmission are deferred.

[Release checklist](docs/RELEASE_CHECKLIST.md) · [Validation report](docs/VALIDATION_REPORT.md) · [Deployment](docs/DEPLOYMENT.md)
