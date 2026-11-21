# Forge

Forge is an independently built, self-hosted Git collaboration platform. The current milestone provides first-run account setup and login, admin user management, private and public repositories, native bare Git storage, scoped personal access tokens, Git smart HTTP clone/fetch/push, repository browsing and commit history, and a pull-request workflow with comments, reviews, merge commits, and conflict checks. It uses native Git and does not embed another hosting product.

## Local development

Requirements: Windows 11, Docker Desktop, Git, Python 3.10+, and Node.js 20+.

1. Copy `.env.example` to `.env` and replace the secrets.
2. Run `docker compose up --build` from PowerShell.
3. Open `http://localhost:8080`. On first run, create the administrator using the setup secret from `.env`.

The API is available at `/api/v1`; interactive OpenAPI docs are at `/docs`. Git repositories are stored in the `forge-data` volume, separately from PostgreSQL metadata. Git smart HTTP uses native `git http-backend`. Create a scoped token in **Settings → Personal access tokens**; enter your Forge username and the token when Git prompts for credentials. Pull requests are available from the workspace navigation. The Compose frontend serves local HTTP for development; put a TLS reverse proxy in front before using Git transport over an untrusted network.

## Future enhancements

The following ideas are possible next steps; they are not implemented in the current milestone or committed release dates.

### Collaboration and project management

- Organizations, teams, and repository-level role permissions.
- Issue tracking with labels, milestones, assignees, and links between issues and pull requests.
- Project boards and saved repository views.
- Pull-request quality-of-life improvements such as draft state, requested reviewers, branch protection, and configurable merge strategies.

### Git and developer workflows

- SSH Git transport and deploy keys.
- Webhooks and integrations for chat, editors, and external build systems.
- CI runners and build status checks on pull requests.
- Repository releases, tags, and artifact or package storage.
- Improved repository search, code search, and notification preferences.

### Security and operations

- Optional SSO, multi-factor authentication, and finer-grained token controls.
- Audit events, security notifications, and configurable session policies.
- Documented backup and restore tooling for both Git data and database metadata.
- Production deployment guidance, TLS configuration, health monitoring, metrics, and structured logs.
- Retention policies, storage management, and tested upgrade procedures.

## Current limitations

- Local Compose is intended for development and evaluation; it is not a hardened production deployment.
- The default frontend is served over HTTP. Configure TLS before exposing Forge beyond a trusted local network, especially for Git operations.
- Repository data and PostgreSQL metadata use separate Docker volumes. A complete backup must preserve both consistently.
- Organizations, SSH transport, issues, project boards, CI runners, and the other roadmap items above are not available yet.

## Development

Backend: `cd backend; python -m venv .venv; .\.venv\Scripts\Activate.ps1; pip install -r requirements.txt; alembic upgrade head; uvicorn app.main:app --reload`

Backend tests: `cd backend; pip install -r requirements-dev.txt; python -m pytest -q`

Frontend: `cd frontend; npm ci; npm run dev`

Set `DATABASE_URL` and `FORGE_DATA_DIR` as needed. Do not commit `.env` or production secrets.
