# LeadFlow

LeadFlow turns inbound inquiries into CRM records and ready-to-send replies, for recruitment teams.

Messages arrive from a **website form**, a **Gmail inbox** and **WhatsApp Business**. LeadFlow:

1. classifies each one with **Gemini** as *employer*, *candidate* or *spam*, and extracts the name,
   company, role and urgency;
2. creates or updates the contact, company and deal in **HubSpot**, without duplicates;
3. posts urgent employer leads to **Slack**;
4. drafts a first reply, which a person approves in the **admin dashboard** before it is sent;
5. logs every failed run, with a link to the run in n8n.

## How it works

LeadFlow has three parts:

- **n8n** handles delivery: the triggers, HubSpot writes, Slack posts and sending replies. It holds
  every channel and CRM credential.
- **The backend** (FastAPI, Python) does the decision-making: classification, duplicate detection,
  building the HubSpot and Slack payloads, drafts, accounts and the failure log.
- **The admin dashboard** (Next.js) is where people approve replies, confirm inquiries the AI was
  unsure about, and work through failures.

```
            n8n                                     backend (FastAPI)                 dashboard (Next.js)
 ┌─────────────────────────────────┐          ┌───────────────────────────────┐     ┌──────────────────────┐
 │ Intake: Website form (webhook)  │          │ POST /v1/intake/{channel}     │     │ Inbox                │
 │ Intake: Gmail       (polling)   │──HTTP──► │  store once → Gemini → draft  │     │  approve drafts      │
 │ Intake: WhatsApp    (Meta)      │◄─plan─── │  → routing plan               │     │  confirm types       │
 │        ▼                        │          │                               │     │  retry failures      │
 │ Route inquiry                   │          │                               │     │ All inquiries        │
 │  HubSpot contact/company/deal   │──HTTP──► │ POST /v1/inquiries/{id}/routed│     │ Failure log          │
 │  + note, Slack #sales if urgent │          │                               │     └──────────┬───────────┘
 │        ▲                        │◄─────────│ type confirmed in dashboard   │◄──── /api/* ───┘
 │ Send reply (Gmail / WhatsApp)   │◄─────────│ draft approved in dashboard   │  (session cookie)
 │ Error handler ──────────────────┼──HTTP──► │ POST /v1/failures             │
 │        └─ Slack #ops            │          │                               │
 └─────────────────────────────────┘          └───────────────────────────────┘
```

## Repository layout

| Path | What |
|---|---|
| `backend/src/` | FastAPI app: `main.py`, `config.py`, `classifier.py` (Gemini), `intake.py`, `routing.py` (HubSpot/Slack payloads), `accounts.py` (dashboard sign-in), `api/` |
| `backend/src/prompts/classify_extract.md` | The classification, extraction and draft-reply prompt |
| `backend/migrations/` | Alembic migrations (run automatically when the container starts) |
| `backend/tests/` | Unit tests |
| `backend/docker-compose.yml`, `backend/Dockerfile`, `backend/.env.example` | Local stack (Postgres, backend, n8n) and configuration |
| `frontend/` | Admin dashboard (Next.js 16, Tailwind) |
| `n8n/build_workflows.py` | Generates the six n8n workflows |
| `n8n/workflows/*.json` | The generated workflows, with default values (don't edit these by hand) |
| `devtools/n8n_dev_setup.py` | Imports credentials and workflows into the local n8n and publishes them |
| `devtools/hubspot_check.py` | Checks a HubSpot service key: scopes, pipelines, associations |

## Getting started

You need Docker, [uv](https://docs.astral.sh/uv/) and Node.js 20 or newer.

**1. Configure.**

```bash
cd backend
cp .env.example .env
```

Fill in `.env`. Generate the secrets with `openssl rand -hex 24`. Without a Gemini key, set
`AI_PROVIDER=stub` to use a keyword classifier instead. Set `ADMIN_SEED_EMAIL` and
`ADMIN_SEED_PASSWORD` for your first dashboard account.

**2. Start Postgres, the backend and n8n.**

```bash
docker compose up -d --build    # n8n's first start runs migrations and takes a few minutes
```

When the backend container starts, it updates the database and creates the seed admin account if
it doesn't exist yet. It never changes an account that already exists.

**3. Load the workflows into n8n** (from the repository root):

```bash
uv run --project backend python devtools/hubspot_check.py   # optional: check the HubSpot key first
uv run --project backend python devtools/n8n_dev_setup.py
```

**4. Start the dashboard.**

```bash
cd frontend
npm install
npm run dev
```

| URL | |
|---|---|
| <http://localhost:3000> | Admin dashboard: sign in with the seed account |
| <http://localhost:5678> | n8n (create the owner account on first visit) |
| <http://localhost:8000/docs> | Backend API reference |

Until you set `SLACK_BOT_TOKEN` in `backend/.env`, the Slack token is fake and Slack steps fail on
purpose. This lets you see the error workflow log a failure in the dashboard's failure log.

## Admin dashboard

The dashboard is in `frontend/`. Each page shows a list on the left and the selected item on the
right, with live counts across the top.

- **Inbox:** everything that needs a person: draft replies to approve, inquiries whose type the AI
  wasn't sure about, and messages that couldn't be classified.
- **All inquiries:** every message, with search and filters by type. Each inquiry shows the
  original message, the AI's analysis, the draft reply and links to the HubSpot records and the n8n run.
- **Failure log:** failed n8n runs and backend errors, with links to the n8n execution and a
  "Mark resolved" button.

**Accounts.** People sign in with an email and password. The backend stores scrypt password hashes
and keeps sessions in an HttpOnly cookie. To add someone or reset a password, run from `backend/`:

```bash
uv run recruit-intake create-admin --email sam@example.com --name Sam
```

**How the dashboard reaches the backend.** The browser only calls `/api/*` on the dashboard's own
address. A Next.js route forwards those calls to the backend at `BACKEND_URL` (default
`http://localhost:8000`), so no CORS setup is needed. The backend accepts signed-in changes only
from `DASHBOARD_URL`. Scripts can call `/api` with `Authorization: Bearer <ADMIN_TOKEN>`.

**Live updates.** The dashboard keeps a WebSocket open to the backend. Whenever an inquiry, draft
or failure changes, from any source (n8n, the website form, another reviewer), every open dashboard
refreshes within a moment and shows a notice for new inquiries. The sidebar shows **Live** while
connected. If the socket drops, it reconnects automatically and checks for updates every 30
seconds in the meantime.

The Next.js proxy can't forward a WebSocket, so the browser connects straight to the backend at
`PUBLIC_BASE_URL` (`/api/live`). It first gets a one-time ticket through the proxy using its
sign-in cookie, and the backend accepts the socket only with that ticket and only from
`DASHBOARD_URL`. In production, `PUBLIC_BASE_URL` must be reachable from reviewers' browsers, and
any reverse proxy in front of the backend must allow WebSocket upgrades. Updates are shared in
memory, so run the backend as a single process; with several workers they would need to go through
Postgres LISTEN/NOTIFY or Redis.

## Connecting the channels

### HubSpot

1. In HubSpot, go to **Development → Keys → Service keys** and create a key with read and write
   access to contacts, companies and deals.
2. Put it in `backend/.env` as `HUBSPOT_SERVICE_KEY`. The dev setup copies it into n8n's
   "HubSpot service key" credential.
3. Run `uv run --project backend python devtools/hubspot_check.py`. It lists your deal pipelines
   and stages. Copy the IDs into `HUBSPOT_PIPELINE_ID` and `HUBSPOT_DEAL_STAGE_ID`. Stage IDs differ
   from one account to another, and newer accounts use numeric IDs.
4. Run it again with `--write`. It creates a test contact, company, deal and note the same way the
   workflow does, checks how they're linked, and then deletes them.

### Slack

LeadFlow posts urgent employer leads to the sales channel and workflow failures to the ops channel.

1. At <https://api.slack.com/apps>, choose **Create New App → From scratch** and pick your workspace.
2. Under **OAuth & Permissions → Bot Token Scopes**, add `chat:write`. Then click
   **Install to Workspace** and copy the **Bot User OAuth Token** (`xoxb-…`).
3. Put it in `backend/.env` as `SLACK_BOT_TOKEN`. Set `SLACK_SALES_CHANNEL` and `SLACK_OPS_CHANNEL`
   if your channels aren't `#sales` and `#ops`.
4. In Slack, invite the bot to both channels: `/invite @YourAppName`.
5. Re-run the n8n setup script. It updates the "Slack bot" credential and rebuilds the workflows
   with your channel names.

### Gmail

The Gmail nodes sign in with OAuth, so you need your own Google Cloud OAuth client (free).

1. <https://console.cloud.google.com>: create a project, then **APIs & Services → Library → Gmail API → Enable**.
2. **OAuth consent screen**: choose *External* for a personal account or *Internal* for Workspace.
   While the app is in *Testing*, add the Gmail address under **Test users**.
3. **Credentials → Create credentials → OAuth client ID**: choose *Web application*, with the
   redirect URI `http://localhost:5678/rest/oauth2-credential/callback`.
4. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `INBOX_ADDRESS` in `backend/.env`, then
   re-run `devtools/n8n_dev_setup.py`.
5. In n8n, open **Credentials → "Gmail (shared inbox)"**, click **Sign in with Google**, and then
   publish **Intake: Gmail**.

Which mail is picked up:
- Only mail matching `in:inbox -category:promotions -category:social -category:updates -category:forums`,
  read or unread. Change the search with `build_workflows.py --gmail-query`.
- Newsletters, auto-replies and the inbox's own mail are skipped.

Replies to emails go out from the same inbox, in the original thread.

While the consent screen is in *Testing* with an External user type, Google ends the sign-in after
7 days. When sending starts failing with an auth error, sign in again.

### WhatsApp

1. Create a Meta developer app (type *Business*) and add the WhatsApp product.
2. On **WhatsApp → API Setup**, copy the access token, the *Phone number ID* and the
   *WhatsApp Business Account ID*. Then add and verify your phone as a recipient.
3. Copy the *App ID* and *App Secret* from **App settings → Basic**. The app must be subscribed to
   the WhatsApp Business Account.
4. Expose n8n over HTTPS, for example with `cloudflared tunnel --url http://localhost:5678`.
5. Set `N8N_PUBLIC_URL`, `META_APP_ID`, `META_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`,
   `WHATSAPP_BUSINESS_ACCOUNT_ID` and `WHATSAPP_PHONE_NUMBER_ID` in `backend/.env`, then re-run
   `devtools/n8n_dev_setup.py`.

A quick tunnel's URL changes every time it restarts. When it does, update `N8N_PUBLIC_URL` and
re-run the setup. WhatsApp free-text replies only work within 24 hours of the customer's last message.

### Website form

Point any form at `https://<n8n>/webhook/inquiry/webform?secret=<WEBFORM_SECRET>`. It accepts
JSON or form-encoded posts, and recognises common field names such as `name`, `email`,
`your-email`, `phone`, `company` and `message`.

## How inquiries are handled

**Each message is processed once.** Messages are stored under `(source, message id)`, where the
message id is the WhatsApp message id, the Gmail message id, or the form's submission id or
content hash. Each message is classified once. After n8n reports it as routed, any redelivery is
skipped.

**No duplicate CRM records.**
- **Contacts** are matched by email, then by phone. Fields on existing contacts are only filled in
  if empty, never overwritten.
- **Companies** are matched by email domain, then by name. Free-mail domains like gmail.com are
  ignored.
- **Deals:** an employer with an open deal gets a note on that deal, not a new one.

**Low confidence.** When the AI's confidence is below `REVIEW_CONFIDENCE_THRESHOLD` (default 0.6),
nothing goes to HubSpot. The inquiry waits in the Inbox until someone picks the type.

**Replies.** Each employer and candidate inquiry gets a draft reply. Nothing is sent until someone
approves it in the dashboard. If sending fails, the draft stays in the Inbox and can be sent again.

**Failures.** n8n's HTTP and HubSpot steps retry 3 times. If a workflow still fails, the error
workflow logs it to the backend and alerts Slack #ops. Messages that couldn't be classified get a
"Retry" button in the Inbox.

## Deployment

**Backend.** Run `backend/Dockerfile` with Postgres, behind HTTPS, at an address n8n can reach.
Configure it with the variables in `backend/.env.example`. Set `DASHBOARD_URL` to the dashboard's
public `https://` URL; this also marks the session cookie Secure.

The **Backend image** GitHub workflow (`.github/workflows/backend-image.yml`) lints and tests the
backend. It then pushes the image to `ghcr.io/<owner>/leadflow-backend`, tagged `latest` on every
push to `main`, `sha-<commit>` on every build and `1.2.3` for a `v1.2.3` tag. To run it on Render:

1. Create a Postgres database, for example on Neon or Render.
2. Create a **Web Service → Existing image** with `ghcr.io/<owner>/leadflow-backend:latest`. If the
   package is private, add a registry credential: your GitHub username and a personal access token
   with `read:packages`. Otherwise make the package public under the repository's **Packages**.
3. Add the variables from `backend/.env.example`. Paste the database's connection string into
   `DATABASE_URL` as given: the backend converts `postgresql://…?sslmode=require` for its driver.
   On Neon, use the direct connection string (connection pooling off): the backend is a single
   process with its own small pool, so it doesn't need Neon's pooler. Set `PUBLIC_BASE_URL` to the
   service's `https://…onrender.com` URL. The container listens on Render's `$PORT`, runs migrations and
   creates the seed admin on every start.
4. Set the health check path to `/health`. To deploy each new image automatically, copy the
   service's **Deploy hook** URL and call it after the push, or redeploy from Render's dashboard.

**Dashboard.** Run `npm run build && npm start` in `frontend/`, with `BACKEND_URL` set to the
backend's address.

**Workflows.** Generate them with your own values:

```bash
python3 n8n/build_workflows.py --service-url https://leadflow.example.com \
  --gmail-sender-name "Recruitment Team" --whatsapp-phone-number-id 123456789012345 \
  --sales-channel "#sales" --ops-channel "#ops" --out build/workflows
```

In n8n, create these credentials first:

| Credential (type) | Value |
|---|---|
| **Intake service (X-API-Key)** (Header Auth) | Name `X-API-Key`, value = `SERVICE_API_KEY` |
| **Intake callback (X-Intake-Secret)** (Header Auth) | Name `X-Intake-Secret`, value = `N8N_WEBHOOK_SECRET` |
| **HubSpot service key** (HubSpot App Token) | The service key |
| **Slack bot** (Slack API) | A bot token with `chat:write`, invited to #sales and #ops |
| **Gmail (shared inbox)** (Gmail OAuth2) | OAuth client ID and secret, then *Sign in with Google* |
| **WhatsApp Business** (WhatsApp API) | A system-user access token and the business account ID |
| **WhatsApp trigger (Meta app)** (WhatsApp OAuth) | Meta app ID and secret |

Then import the workflow files. **Publish them in this order:** Error handler → Route inquiry →
Send reply → the three intake workflows. n8n won't publish a workflow before the sub-workflows it
calls, or while any of its credentials is missing.

## Development

```bash
cd backend
uv sync
uv run pytest                                   # unit tests, no network
uv run ruff check .. && uv run ruff format ..   # lint and format the whole repository
uv run recruit-intake try-classifier tests/fixtures/inquiries.json   # real Gemini calls on sample messages
uv run alembic revision --autogenerate -m "..."                      # after changing models

cd ../frontend
npm run lint && npm run build

cd ..
python3 n8n/build_workflows.py    # after editing it; a test fails if the committed JSON is stale
```

n8n is pinned to version 3.4.1. Node parameters and behaviour were checked against that version,
so check them again before upgrading.
