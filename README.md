# Recruitment inquiry intake: n8n workflows + Python service

Website form, shared Gmail inbox and WhatsApp Business inquiries are captured by **n8n**, classified
by **Gemini** (employer / candidate / spam, plus name, company, role and urgency), written to
**HubSpot** without duplicates, and urgent employer leads are posted to **Slack**. A first reply
is drafted for a person to approve before n8n sends it.

**n8n does the plumbing** (triggers, HubSpot, Slack, sending). It holds every channel and CRM
credential, and the client can open and edit it. **The Python service does the thinking**:
AI classification, duplicate detection, building the HubSpot/Slack payloads, storing drafts,
the review page, and the failure log.

```
                 n8n                                       intake service (FastAPI)
 ┌──────────────────────────────────────┐            ┌──────────────────────────────────┐
 │ Intake: Website form  (webhook)      │            │ POST /v1/intake/{webform|        │
 │ Intake: Gmail         (Gmail poll)   │──HTTP────► │      gmail|whatsapp}             │
 │ Intake: WhatsApp      (Meta trigger) │ ◄─plans─── │  store once → Gemini → draft →   │
 │        │ split, keep employer/candidate            │  routing plan                    │
 │        ▼                             │            │                                  │
 │ Route inquiry                        │            │                                  │
 │  HubSpot: search/create contact,     │            │                                  │
 │  company, open deal → note           │──HTTP────► │ POST /v1/inquiries/{id}/routed   │
 │  Slack #sales if urgent employer     │            │                                  │
 │        ▲ webhook                     │ ◄──────────│ reviewer resolves unsure inquiry │
 │ Send reply (Gmail / WhatsApp)◄──webhook───────────│ reviewer approves draft (/review)│
 │ Error handler (all workflows) ───────┼──HTTP────► │ POST /v1/failures  (failure log) │
 │        └─ Slack #ops                 │            │                                  │
 └──────────────────────────────────────┘            └──────────────────────────────────┘
```

## What's where

| Path | What |
|---|---|
| `n8n/workflows/*.json` | The six workflows to import (generated, don't edit by hand) |
| `n8n/build_workflows.py` | Generates them; pass the client's service URL, sender, channels |
| `src/recruit_intake/` | The service: `classifier.py` (Gemini), `intake.py`, `routing.py` (HubSpot/Slack payloads), `api/` |
| `src/recruit_intake/prompts/classify_extract.md` | The classification prompt |
| `devtools/` | Local HubSpot mock, n8n dev setup, end-to-end check |
| `tests/` | Unit tests (`uv run pytest`) |

## Run it locally (everything, including n8n)

```bash
cp .env.example .env            # fill the secrets (openssl rand -hex 24); for a demo set
                                #   AI_PROVIDER=stub  HUBSPOT_API_BASE=http://hubspot-mock:8000
docker compose --profile dev up -d --build    # first n8n start takes a few minutes (migrations)
uv run python devtools/n8n_dev_setup.py       # import credentials + workflows into n8n, publish
uv run python devtools/e2e_check.py           # 8 scenarios through the real n8n webhooks
```

| URL | |
|---|---|
| <http://localhost:5678> | n8n (create the owner account on first visit) |
| <http://localhost:8000/review> | Review page: any username, password = `ADMIN_TOKEN` |
| <http://localhost:8000/docs> | Service API |
| <http://localhost:8090/_state> | HubSpot mock: what n8n wrote |

Dev credentials use a fake Slack token, so Slack steps fail on purpose. That shows the error
workflow logging the failure to the review page.

### Connecting Gmail

The Gmail nodes sign in with OAuth, so you need your own Google Cloud OAuth client (free). This works
with a personal Gmail account for testing, and with the client's Google Workspace inbox in production.

1. <https://console.cloud.google.com>: create a project, then **APIs & Services → Library → Gmail API → Enable**.
2. **APIs & Services → OAuth consent screen**: user type *External* (personal account) or *Internal*
   (Workspace), app name, your email. While the app is in *Testing*, add the Gmail address under
   **Test users**.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID**: type *Web application*,
   authorized redirect URI `http://localhost:5678/rest/oauth2-credential/callback` (for a deployed
   n8n, `https://<n8n host>/rest/oauth2-credential/callback`; n8n shows the exact URL in the credential).
4. Put the client ID and secret in `.env` as `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, set
   `INBOX_ADDRESS` to the Gmail address, then `docker compose up -d intake && uv run python devtools/n8n_dev_setup.py`.
   (If the setup already ran with placeholders, open the credential in n8n and paste the ID/secret there.)
5. In n8n: **Credentials → "Gmail (shared inbox)" → Sign in with Google**, choose the account, allow access.
6. Open **Intake: Gmail** and publish it. Then send yourself an email from another address. Within a
   minute it appears in n8n's executions and on `/review`. Approve the draft and the reply lands in
   the same thread.

Notes:
- **Which mail counts:** the trigger only picks up mail matching
  `in:inbox -category:promotions -category:social -category:updates -category:forums`. Newsletters,
  auto-replies and the inbox's own mail are also skipped. Change the search with
  `build_workflows.py --gmail-query`.
- **Read status doesn't matter:** mail is picked up whether or not someone already opened it in Gmail.
- **Reading and sending:** n8n's Gmail credential asks for `gmail.modify` and `gmail.compose` scopes.
- **Token expiry:** while the consent screen is in *Testing* with an External user type, Google expires
  the sign-in after 7 days. Sign in again when sends start failing with an auth error. A Workspace
  *Internal* app (production) doesn't have this limit.
- **End-to-end email test:** `uv run python devtools/e2e_check.py --gmail-to you@example.com` sends
  step 7's reply for real, from the connected account to that address.

### Testing with a real WhatsApp number

1. In a Meta developer app (type *Business*) with the WhatsApp product, open **WhatsApp → API Setup**
   and copy the temporary access token, the test number's *Phone number ID* and the
   *WhatsApp Business Account ID*. Under "To", add and verify your own phone so replies can reach it.
   Copy the *App ID* and *App Secret* from **App settings → Basic**.
2. Expose n8n over HTTPS, e.g. `cloudflared tunnel --url http://localhost:5678`.
3. Put the values in `.env` (`N8N_PUBLIC_URL=https://<tunnel>/`, `META_APP_ID`, `META_APP_SECRET`,
   `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_BUSINESS_ACCOUNT_ID`, `WHATSAPP_PHONE_NUMBER_ID`), then
   `docker compose up -d n8n && uv run python devtools/n8n_dev_setup.py`.
4. Message the test number from your phone. The inquiry shows up on `/review`; approve the draft
   and the reply arrives on WhatsApp.

The quick-tunnel URL changes on every restart; after a new one, update `N8N_PUBLIC_URL` and re-run
the setup so n8n re-registers the webhook. Temporary tokens last 24 h.

## Deploying for the client

### 1. The service

Run the Docker image (or `uvicorn recruit_intake.main:app`) with Postgres, behind HTTPS, where
the client's n8n can reach it. Configure it from `.env.example`. Key settings:

| Setting | Notes |
|---|---|
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Google AI Studio key; default model `gemini-3.8-flash` |
| `SERVICE_API_KEY` | n8n sends it as `X-API-Key` |
| `N8N_WEBHOOK_SECRET`, `N8N_SEND_REPLY_URL`, `N8N_ROUTE_URL` | How the service calls n8n |
| `ADMIN_TOKEN` | Review page password |
| `WEBFORM_SECRET` | The website form must post with `?secret=` |
| `HUBSPOT_PIPELINE_ID`, `HUBSPOT_DEAL_STAGE_ID`, `HUBSPOT_PORTAL_ID` | From HubSpot → Settings → Objects → Deals → Pipelines |

Migrations run on container start (`alembic upgrade head`).

### 2. The workflows

```bash
python3 n8n/build_workflows.py --service-url https://intake.agency.example \
  --gmail-sender-name "Recruitment Team" \
  --whatsapp-phone-number-id 123456789012345 --sales-channel "#sales" --ops-channel "#ops" \
  --out build/client-workflows
```

In n8n, create these credentials first (Settings → Credentials):

| Credential (type) | Value |
|---|---|
| **Intake service (X-API-Key)** (Header Auth) | Name `X-API-Key`, value = `SERVICE_API_KEY` |
| **Intake callback (X-Intake-Secret)** (Header Auth) | Name `X-Intake-Secret`, value = `N8N_WEBHOOK_SECRET` |
| **HubSpot private app** (HubSpot App Token) | Private app with contacts/companies/deals read+write |
| **Slack bot** (Slack API) | Bot token with `chat:write`; invite the bot to #sales and #ops |
| **Gmail (shared inbox)** (Gmail OAuth2) | Google OAuth client ID + secret, then *Sign in with Google* as the shared inbox (see "Connecting Gmail") |
| **WhatsApp Business** (WhatsApp API) | System-user access token + business account ID |
| **WhatsApp trigger (Meta app)** (WhatsApp OAuth) | Meta app ID + secret |

Then import the six JSON files (Workflows → Import from file). Open any node marked red and select
its credential. **Publish in this order**: Error handler → Route inquiry → Send reply →
the three Intake workflows. n8n refuses to publish a workflow before the sub-workflow it calls,
and refuses one whose credentials don't exist. If WhatsApp isn't set up yet, create a placeholder
WhatsApp credential so "Send reply" can be published, and leave "Intake: WhatsApp" unpublished.

Finally, point the website form at `https://<n8n>/webhook/inquiry/webform?secret=<WEBFORM_SECRET>`
(JSON or form-encoded; common field names like `name`, `your-email`, `message` are recognised).

## Behaviour

**Duplicates.** The service stores each message under `(source, message id)`: WhatsApp message id,
email `Message-ID`, or the form's submission id / content hash. A message is classified once.
Once n8n reports it routed, any redelivery returns `route: "skip"`. In HubSpot, contacts are
matched by email, then phone/mobile; existing contacts are only *filled in*, never overwritten.
Companies are matched by email domain (free-mail domains ignored), then name. A follow-up from an
employer with an open deal adds a note to that deal instead of creating a new one.

**Low confidence.** Below `REVIEW_CONFIDENCE_THRESHOLD` (0.6) an inquiry waits on `/review`.
When a person picks the type, the service calls n8n's *Route inquiry* webhook.

**Drafts.** Each employer or candidate inquiry gets a draft reply. On `/review` a person edits,
approves or rejects it. Approve calls n8n's *Send reply* workflow. Replies to Gmail inquiries go
out from the shared inbox **in the original thread**. Web form leads get a new email ("Re: <subject>").
WhatsApp replies go through the WhatsApp node. If sending fails, the draft stays retryable. WhatsApp free-text
replies only work within 24 h of the customer's last message.

**Failures.** n8n HTTP and HubSpot nodes retry 3× (5 s apart). Any workflow failure runs
*Error handler*, which posts the n8n error to `/v1/failures` and alerts Slack #ops. Classification
failures are logged by the service itself. Everything appears under "Failure log" on `/review`,
with a link to the n8n execution and a "Mark resolved" button. Messages that couldn't be
classified get a "Retry" button.

## Development

```bash
uv sync
uv run pytest                     # 42 tests, no network
uv run ruff check . && uv run ruff format .
python3 n8n/build_workflows.py    # after editing it; a test fails if the JSON is stale
uv run recruit-intake try-classifier tests/fixtures/inquiries.json   # real Gemini calls (11)
uv run alembic revision --autogenerate -m "..."                      # after model changes
```
