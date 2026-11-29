# Local hosting with Docker

This runs the release configuration on one computer instead of the remote server. `compose.release.yaml` and the GitHub workflows are unchanged. The overlay `compose.local.yaml` adds two services:

- `seed`: a one-shot service that creates the synthetic training incident and its forecast on an empty database, so that `GET /api/demo` returns `available`. It does nothing if the demo is already available.
- `tunnel`: an optional Cloudflare quick tunnel, profile `public`, that gives a temporary public `https://*.trycloudflare.com` address.

## Requirements

- Docker Desktop with Linux containers. Allow about 6 GB of free disk space.
- Free port 8080. Change `WHICH_WAY_FRONTEND_PORT` in `.env.local` if it is taken.
- Internet access for the image builds, the base map (`tiles.openfreemap.org`), NASA FIRMS live fires, and the tunnel.

## Run (Windows PowerShell, from the repository root)

```powershell
powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1
powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Public
powershell -ExecutionPolicy Bypass -File deploy\local\up.ps1 -Down
```

- The first command runs everything on this computer.
- `-Public` also starts the tunnel and prints the public URL.
- `-Down` stops the stack. The data volumes are kept.

On the first run the script does the following:

1. Creates `.env.local` from `.env.local.example`.
2. Generates the operator login (user `operator`, random password in `secrets/operator-password.txt`) and its bcrypt `secrets/operator.htpasswd`. The `secrets/` folder is ignored by git.
3. Builds both images.
4. Starts `backend` and `frontend`, then runs `seed`.

The equivalent commands are:

```powershell
docker compose --env-file .env.local -f compose.release.yaml -f compose.local.yaml -p which-way-local build backend frontend
docker compose --env-file .env.local -f compose.release.yaml -f compose.local.yaml -p which-way-local up -d --wait backend frontend
docker compose --env-file .env.local -f compose.release.yaml -f compose.local.yaml -p which-way-local run --rm seed
docker compose --env-file .env.local -f compose.release.yaml -f compose.local.yaml -p which-way-local --profile public up -d tunnel
```

## Check

- `http://127.0.0.1:8080/api/health` returns `{"status":"ok"}`.
- `/` (Citizen) and `/demo` (training incident with a route) open without a login.
- `/operator` returns 401 until you log in with the operator credentials.

## Open the seeded incidents

The seed creates two incidents and prints their IDs at the end (`Training incident ID: …` and `EMSR435 incident ID: …`). To read them again later: `docker compose --env-file .env.local -f compose.release.yaml -f compose.local.yaml -p which-way-local logs seed`. Without Docker, run the seed against a local backend: `python deploy/local/seed_demo.py http://127.0.0.1:8000` (add `--historical` to seed only EMSR435).

- Operator: open `/operator`, press **Situations**, type the ID into **Open incident by ID** and press **Open**. The dashboard switches to the incident's scenario (for EMSR435: the Chornobyl 2020 historical replay) and loads its active forecast; no new incident is created.
- Citizen: open `/citizen?incident_id=<EMSR435 incident ID>`. The same link is in the operator's incident panel under **Open Citizen Interface**.

## Limits

- The quick tunnel URL changes every time the tunnel restarts. It has no uptime guarantee and is meant for demonstrations.
- Behind the tunnel all visitors share one client address, so the release rate limits (forecast launch 1 r/s, commands 5 r/s) apply to everyone together.
- The data is local and synthetic. Nothing is copied from the former server.

## Hosts behind a proxy

On some hosts the containers have no direct internet access, only Docker Desktop's built-in proxy (`http.docker.internal:3128`). This happens, for example, when Windows uses a system proxy. Symptoms: `/api/live-fires` returns `unavailable`, and the quick tunnel never registers. `up.ps1` detects this from `docker info` (or from `WHICH_WAY_OUTBOUND_PROXY` in `.env.local`) and adds `compose.proxy.yaml`:

- The backend sends its NASA FIRMS downloads through the proxy.
- `cloudflared` ignores proxies when it registers a quick tunnel, so a small relay service (`tunnel-registration`) forwards that single HTTPS connection through the proxy with `CONNECT`. TLS stays end to end. The tunnel itself then runs over `--protocol http2`.
