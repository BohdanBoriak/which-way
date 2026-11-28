# WHICH WAY

WHICH WAY is an experimental wildfire evacuation decision-support prototype for the 12th CASSINI Hackathon. The reproducible `scenario_demo_01` uses synthetic data to demonstrate wildfire forecasts, modeled road closures, evacuation routes and locally encoded warning messages.

## Run locally

Start Docker and run the following commands from the repository root.

```powershell
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8080/api/health
```

The FastAPI backend supports scenarios, incidents, forecasts, published GeoJSON, time-constrained routing and Galileo EWSS CAMF encode/decode. Manifest 1.0 is the default. The coordinated Manifest 1.1 preview adds evacuation deadlines and opt-in Operator route comparisons. The local Vue bootstrap exposes `/operator` and `/citizen`. The integrated workflows are tracked in [frontend PR #8](https://github.com/BohdanBoriak/which-way/pull/8).

## Demonstration release

Use the [deployment runbook](docs/DEPLOYMENT.md) for the separate release Compose setup. Review [acceptance status](docs/RELEASE_CHECKLIST.md) before opening external HTTPS access. Follow the [jury demo](docs/DEMO_SCRIPT.md) after frontend acceptance and keep a [rollback checkpoint](docs/ROLLBACK.md). See the [v0.1.0 candidate notes](CHANGELOG.md) for scope and known limits.

- [Windows Python setup, tests, and Docker](docs/DEVELOPMENT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Product concept](docs/PRODUCT_CONCEPT.md)
- [Mathematical requirements](docs/MATHEMATICAL_REQUIREMENTS.md)
- [Hackathon MVP scope](docs/MVP_SCOPE.md)
- [Integration](docs/INTEGRATION.md) and [frontend handoff](docs/FRONTEND_HANDOFF.md)
- [Validation report](docs/VALIDATION_REPORT.md)
- [Repository rules](AGENTS.md)
