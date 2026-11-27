# WHICH WAY repository instructions

## Engineering

- Put working software first. Apply KISS and YAGNI and add abstractions, frameworks, dependencies, and functionality only when the current task needs them.
- Prefer small, testable modules. Avoid large monolithic source files and share business logic where it is used in more than one place.
- Keep changes within task scope. Report technical debt and known limitations explicitly.
- Write source code, identifiers, API contracts, and repository documentation in English. Use UTF-8 and LF line endings.

## Ownership and Git

- Check Git status before editing. Preserve other developers' changes. Stop and report unexpected conflicts.
- The backend team owns `backend/`. The frontend team owns `frontend/`. Get explicit authorization before changing another team's files.
- Coordinate root configuration, `contracts/`, and shared architecture documentation with both teams.
- Use `main` as the integration branch. The initial bootstrap may be committed directly to local `main`. After that, use short-lived branches with the `backend/`, `frontend/`, `shared/`, or `fix/` prefix.
- Write descriptive Conventional Commit messages, keep pull requests small, and run relevant tests before requesting review.
- Require explicit authorization for pushes, merges, and remote changes. Never force-push `main` or another developer's branch.

## API and scientific integrity

- Treat the agreed OpenAPI specification under `contracts/` as the canonical public API contract. Keep the FastAPI-generated OpenAPI schema consistent with it. Get approval from both teams for breaking changes.
- Label frontend mocks explicitly. Production code must never silently fall back to fabricated data.
- Distinguish observations, model outputs, and synthetic scenarios. Preserve provenance and never fabricate numerical results, satellite observations, or validation metrics.
- Document changes to mathematical assumptions and algorithms. Validate each implementation with reproducible tests. Validate new code independently of previous proof-of-concept results.
- In retrospective experiments, exclude information unavailable at the forecast cutoff.

## Safety and privacy

- Describe WHICH WAY as an experimental decision-support prototype. Never claim guaranteed route safety or certification as an evacuation system.
- Support explicit no-route and insufficient-data states. Never automatically recommend crossing burned areas based solely on fire arrival time.
- Never send real emergency alerts or represent Galileo EWSS encoding as satellite delivery.
- Never commit secrets, personal location data, or credentials. Keep private application data out of public static storage.

## Completion report

- Report implemented changes, changed files, tests and actual results, unverified functionality, known limitations and blockers, and the local commit SHA. State when no local commit was created.
