# Backend instructions

- Keep the backend a modular monolith. Use Python function calls and typed data structures across modules. Use typed function signatures.
- Keep mathematical engines independent of FastAPI, HTTP, and SQLite. Separate external data adapters from scientific computation.
- Use Pydantic for public API validation. Use explicit, consistent physical units and UTC for absolute timestamps.
- Exchange GeoJSON in WGS84 longitude/latitude order. Choose an appropriate projected coordinate system for metric computations.
- Keep expensive computation off the FastAPI event loop. Introduce a bounded process executor only when the forecast implementation requires one.
- Use Pytest for automated tests. Add scientific libraries only when a current implementation needs them. Do not introduce Celery, Redis, Kafka, RabbitMQ, or Kubernetes.

## Shared storage

- The backend alone writes published forecast artifacts. Give each forecast a unique `forecast_id` and keep published artifacts immutable.
- Publish completed files atomically. Publish the manifest only after all required artifacts are ready.
- Keep SQLite, secrets, raw personal data, and internal working files in private storage. Put only explicitly publishable files in public artifact storage.
- Include or reference source and forecast metadata in public geospatial artifacts.
