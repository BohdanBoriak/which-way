# WHICH WAY

WHICH WAY is an experimental wildfire evacuation decision-support prototype for the 12th CASSINI Hackathon. It aims to turn Copernicus observations into forecasts of evacuation access and clear next actions for people receiving warnings.

## Run the foundation

Start Docker and run the following commands from the repository root.

```powershell
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8080/api/health
```

Open the operator or citizen interface at `http://127.0.0.1:8080/operator` or `http://127.0.0.1:8080/citizen`. The live backend supports health, scenarios, and incident creation and retrieval.

- [Windows Python setup, tests, and Docker](docs/DEVELOPMENT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Product concept](docs/PRODUCT_CONCEPT.md)
- [Mathematical requirements](docs/MATHEMATICAL_REQUIREMENTS.md)
- [Hackathon MVP scope](docs/MVP_SCOPE.md)
- [API and frontend handoff](contracts/README.md)
- [Repository rules](AGENTS.md)
