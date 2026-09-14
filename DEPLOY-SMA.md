# HeyForm — Tester Environment

## Quick Start

```bash
./tester-env deploy    # Build image from source, start app+mongo+keydb, wait for /health/ready
./tester-env seed      # Deterministic seed: workspace, 4 forms, submissions
./tester-env verify    # Check /health/ready + deterministic seed assertions (20/20)
./tester-env reset     # compose down -v + remove data volumes (image kept)
./tester-env status    # Show status, URL, readiness
./tester-env logs      # Tail app container logs
./tester-env stop      # Stop containers (preserves data)
```

Full flow from clean slate:

```bash
./tester-env deploy
./tester-env seed      # includes known-good user; SMTP unset so raw signup lands on /verify-email
./tester-env verify
```

## Architecture

App runs from editable source via the upstream multi-stage `Dockerfile`
(pnpm build, serves on 9157). Compose overlay `docker-compose.tester-env.yml`
adds `percona/percona-server-mongodb:4.4` + `eqalpha/keydb:latest`; it does not
shadow upstream compose files.

Two deployment fixes on top of upstream v3.0.3 (both required for browser
agents, upstream behavior otherwise unchanged):

- `packages/server/src/environments/index.ts`: `COOKIE_DOMAIN` uses `??`
  instead of `||`, so explicitly-set-but-empty `COOKIE_DOMAIN=''` means
  host-only cookie (Express omits `Domain`). An explicit `Domain=localhost`
  makes real browsers drop auth cookies on `host.docker.internal` and login
  silently bounces back to `/login`.
- `packages/server/src/config/cors/index.ts`: always allow
  `http://host.docker.internal:<app-port>` alongside configured origins, since
  browser MCP containers reach the app there while `APP_HOMEPAGE_URL` stays
  `http://localhost:<port>`.

Compose pins `NODE_ENV=development` so auth cookies are set WITHOUT the
`Secure` flag (production marks `HEYFORM_SESSION`/`HEYFORM_LOGGED_IN` Secure;
browsers drop them over plain-http localhost). `COOKIE_DOMAIN=''`.

### Ports / Env

- App: host `${APP_PORT:-9157}` -> container 9157 (`/health/ready` reports mongo+redis up).
- Deterministic deployment secrets (documented; local throwaway data only):
  `SESSION_KEY` / `FORM_ENCRYPTION_KEY` defaults in `tester-env`.
- `IMAGE_TAG` (set by `scripts/rl-env`, content-addressed) is honoured;
  default `tester-env-heyform:dev`. `RUN_ID` scopes compose project +
  containers + volumes only, never the image name.

## Deterministic Seed

`tester-env.d/seed.py` builds via the app's own GraphQL API (idempotent):

- Workspace "Acme Feedback" / project "Website"
- 4 forms: Customer Satisfaction Survey (published, logic + `survey_year=2026`
  variable, 2 submissions), Contact Us (published, 1 submission),
  Product Launch RSVP (draft), Old Newsletter Signup (trashed)
- 3 submissions: CSAT Ada 5/5 + Grace 4/5, Contact Alan Turing
- Analytics 7d: visits=2 submissions=2 complete=100%
- Creds: `tester@example.com` / `SmokePass123!` (verified in mongo; SMTP unset)

`tester-env.d/verify.py` asserts the same state (20/20 ALL CHECKS PASSED after
fresh reset -> deploy -> seed -> verify; idempotent reseed passes).

## Browser Smoke (browser-checker evidence, 2026-09-14)

- Login as `tester@example.com` persisted via host-only session cookie;
  dashboard "Good morning, Tester"; created form appears in project list +
  Recent forms.
- Seed views: dashboard FORMS=4 SUBMISSION=3 MEMBERS=1; project Forms/Trash
  tabs list seed names/statuses; CSAT analytics 2/2/100%, submissions table
  Ada 5/5 Yes + detail modal; builder 5 questions + Thank you, logic rule +
  `survey_year=2026`; Contact analytics 1/1/100% Alan Turing.

## Reset Path

```bash
./tester-env reset     # compose down -v + volume rm (mongo/keydb data); image kept
```

Reset wiped the smoke user (login failed `Incorrect email or password`,
re-signup returned true); redeploy returned to ready.

## Baseline

Branch: `tester-env-baseline`
Upstream baseline: `92aa9f4269a8f6b61d5154d00f8a3ca11d5c5ee3` (v3.0.3)
Fork: https://github.com/sma-rl-dev/heyform
