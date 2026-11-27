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

## Backend in Docker

Start Docker with Linux containers. From the repository root, validate the Compose configuration, build the backend image, and start the service:

```powershell
docker compose config --quiet
docker compose build backend
docker compose up --wait backend
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

The backend runs as UID and GID 10001 in the container. The port is published on the host loopback interface. To change the host port, copy `.env.example` to `.env` in the repository root and set `BACKEND_PORT`. Use that port for the health check and Vite proxy.

Compose mounts `public_artifacts` at `/var/lib/which-way/artifacts` and `private_storage` at `/var/lib/which-way/private`. Use `docker compose logs backend` to view startup logs and `docker compose down` to stop the backend. The named volumes persist when the services stop.

## Frontend integration

Use the [contract handoff](../contracts/README.md#frontend-development) to configure the Vite dev server. For deployment, the frontend team's Nginx service will serve the application and forward `/api/` to `http://backend:8000`, preserving the path. Mount `public_artifacts` at `/srv/which-way/artifacts` with `:ro` and serve published files from that directory under `/data/`. Disable directory listings and exclude staging paths from HTTP serving. The frontend service must have no mount for `private_storage`.
