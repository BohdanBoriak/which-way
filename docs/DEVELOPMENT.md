# Development

## Backend on Windows

Install Python 3.12. From the repository root in PowerShell, create a virtual environment and install the backend with its test dependencies:

```powershell
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --constraint requirements.lock '.[test]'
```

Run the backend and tests from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

In another terminal at the repository root, check the endpoint and run the tests:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
Set-Location backend
.\.venv\Scripts\python.exe -m pytest
```

The endpoint returns HTTP 200 with `{"status":"ok"}`.

## Two-service Docker Compose stack

Start Docker with Linux containers and run the following commands from the repository root.

```powershell
docker compose config --quiet
docker compose up --build --wait
Invoke-RestMethod http://127.0.0.1:8080/api/health
Invoke-RestMethod http://127.0.0.1:8080/api/scenarios
```

Open `http://127.0.0.1:8080/operator` or `http://127.0.0.1:8080/citizen`. Both published ports bind to host loopback. Copy `.env.example` to `.env` to override `FRONTEND_PORT` (default 8080) or `BACKEND_PORT` (default 8000). For backend-only Docker development, use `docker compose up --build --wait backend` and the backend port directly. The backend runs as UID and GID 10001.

The backend mounts `public_artifacts` at `/var/lib/which-way/artifacts` and `private_storage` at `/var/lib/which-way/private`. The frontend mounts only `public_artifacts` at `/srv/which-way/artifacts` with `:ro`. Nginx serves allowable files under `/data/forecasts/{forecast_id}/` once the forecast manifest exists. Stage files in `.staging/` outside the served namespace. Public artifact publishing is planned, so an empty volume is expected.

Use `docker compose logs backend frontend` for startup logs and `docker compose down` to stop the stack. Named volumes persist. This configuration supports local use. External deployment requires server-side access checks on operator operations.

## Frontend integration

Use the [contract handoff](../contracts/README.md#frontend-development) to configure the Vite dev server. It proxies `/api/` to the local backend. Set `WHICH_WAY_API_TARGET` when using a different backend port. The Compose Nginx service proxies `/api/` to `http://backend:8000` on the internal network and preserves the request path. See the [frontend handoff](FRONTEND_HANDOFF.md) for live and mock modes.
