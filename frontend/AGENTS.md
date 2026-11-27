# Frontend instructions

- Build the Operator Dashboard and Citizen Interface with Vue 3, TypeScript, and Vite. Use MapLibre GL JS for maps.
- Use the agreed REST API contract and centralize API communication. Use same-origin `/api/` and `/data/` URLs.
- Load published geospatial artifacts over HTTP from the URLs returned by the backend. Never attempt to access Docker volumes from the browser.
- Keep mathematical algorithms in the backend. Display data freshness, forecast version, and relevant limitations.
- Handle loading, errors, unavailable data, and no-route states explicitly. Distinguish synthetic scenarios from real observations.
- Label simulated SOS and Galileo delivery as simulations. Never present them as live emergency service integrations.
- Keep the Citizen Interface simple, responsive, and accessible.
- The frontend team chooses its internal component structure and coordinates ownership of shared components. Get explicit authorization before changing backend files or contracts.
