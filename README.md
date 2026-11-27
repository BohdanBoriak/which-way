# WHICH WAY

WHICH WAY is an experimental wildfire evacuation and crisis response prototype for the 12th CASSINI Hackathon. The planned MVP combines Copernicus observations, wildfire propagation modeling, a Road Clock for time-dependent road availability, adaptive evacuation routing, and Galileo EWSS-compatible warning encoding and decoding.

## Run the foundation

The current backend serves `GET /api/health`. From the repository root with Docker running:

```powershell
docker compose up --build --wait backend
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

The endpoint returns HTTP 200 with `{"status":"ok"}`.

- [Windows Python setup, tests, and Docker](docs/DEVELOPMENT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Hackathon MVP scope](docs/MVP_SCOPE.md)
- [API and frontend handoff](contracts/README.md)
- [Repository rules](AGENTS.md)
