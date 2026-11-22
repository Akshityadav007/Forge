# Forge

Forge's primary purpose is a private Git repository under the user's control, used by multiple AI systems to build and review software. Each AI can receive its own expiring, revocable personal access token with Git read or write scope and use standard Git clone/fetch/push over Git smart HTTP. Private repositories are the default and currently belong to a single user; users have no collaborator permissions across accounts. Pull requests and reviews can provide a useful approval step for AI-generated changes. Forge uses native Git and does not embed another hosting product. The Compose profile is a local-only production build bound to loopback; do not expose it to a LAN or internet without TLS and an explicit identity/access design.

## Local deployment

Requirements: Windows 11, Docker Desktop, Git, Python 3.10+, and Node.js 20+.

1. Copy `.env.example` to `.env` and replace the secrets.
2. Run `docker compose up --build` from PowerShell.
3. Open `http://localhost:8080`. On first run, create the administrator using the setup secret from `.env`.

The API is available at `/api/v1`; interactive OpenAPI docs are at `/docs`. Git repositories are stored in the `forge-data` volume, separately from PostgreSQL metadata. Git smart HTTP uses native `git http-backend`. The UI is served by the official unprivileged NGINX image on port 8080, with a read-only container filesystem and security headers. API, database, and UI health checks gate startup. Create a scoped token in **Settings → Personal access tokens**; enter your Forge username and the token when Git prompts for credentials. Pull requests are available from the workspace navigation. The Compose frontend serves local HTTP for development; put a TLS reverse proxy in front before using Git transport over an untrusted network.

### Internet deployment

The coordinated Caddy/TLS gateway and internet Compose overlay are maintained in the ORION Core Infrastructure repository under `deploy/internet/`. The gateway routes Forge API and Git transport over HTTPS; PostgreSQL and Forge data stay private. The profile is prepared but not cleared for public use until the current image vulnerabilities, missing MFA, firewall policy, and existing-volume recovery rehearsal are addressed. Do not publish Forge's API or web ports directly to public interfaces.

### Encrypted backup and restore

`backup.ps1` creates an age-encrypted archive of PostgreSQL metadata, bare Git data, and `.env`. Install age, set `AGE_RECIPIENT`, and run `.\backup.ps1` from PowerShell. The restore rehearsal and safety instructions are in [docs/backup-restore.md](docs/backup-restore.md). Always restore to newly created volumes first; the script does not migrate or replace existing data.

The API runs as UID 10001. On its first startup, Compose recursively updates ownership of the named `forge-data` volume once. Before deploying this change to an existing Forge instance, create and verify a backup; repository contents remain intact, but filesystem ownership metadata changes.

### Optional ORION Core registry

Forge can advertise its API health to ORION Core without depending on Core for startup. To opt in, create the shared Docker network once (`docker network create orion-backbone`), set `ORION_SERVICE_TOKEN` in `.env` to the Forge token configured under the `forge` key in Core's `CORE_SERVICE_TOKENS_JSON`, and start using `docker compose -f compose.yaml -f compose.orion.yaml up --build -d`. Core must also use its `compose.orion.yaml` overlay. Forge refreshes its 120-second lease every 40 seconds; if Core is unavailable, Forge continues operating and the lease expires. This local bridge uses HTTP and bearer credentials, so keep the network restricted to trusted local containers.

## Product fit review

These features are implemented but are not central to Forge's private, AI-used code repository purpose. Keep them available while reviewing whether they should remain in the product:

- Public repository visibility and public repository discovery. Private repositories remain the default; avoid making repositories public unless deliberately needed.
- Self-registration endpoint. It is already disabled by default; review whether to keep this optional path or rely on administrator-created identities. Registration does not grant new users access to private repositories.

The multi-AI Git workflow is covered by separate named, expiring, revocable PATs for the Forge account and native Git transport. Distinct Forge user accounts do not yet share private repositories; add collaborator permissions only if the intended agent isolation requires it.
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
- Restore automation and production disaster-recovery orchestration beyond the encrypted backup and disposable restore rehearsal documented for this milestone.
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

When running the backend directly from `backend`, configuration loads `../.env`. Set `DATABASE_URL`, `FORGE_DATA_DIR`, `FORGE_SETUP_SECRET`, and `FORGE_TOKEN_SECRET` there. The setup and token secrets must be different generated values of at least 32 characters; startup fails if either is missing, too short, or still an example placeholder. Do not commit `.env` or production secrets.

Redis is not used by the current backend and has been removed from the default Compose stack. When Docker is available after updating an existing stack, run `docker compose up --build -d --remove-orphans` once to remove the old Compose-managed Redis container. The redis-data volume declaration is retained to protect existing volume data; do not run `docker compose down -v` as part of this cleanup.
