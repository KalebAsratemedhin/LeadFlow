# AGENTS.md

Guide for anyone (human or AI agent) working on this repository: what the project is for, how
it is built, what works today, and what is still open. `README.md` is the user-facing setup
guide; this file is the working context behind it.

## 1. What this is for

A fixed-price, 7-day job for a small recruitment agency. It receives ~40 inquiries a day through a
**website form**, a **shared email inbox** and **WhatsApp Business**. Today one person reads
every message and copies the details into HubSpot by hand. The goal is to automate that.

### Client requirements (from the brief)

| # | Requirement | Status |
|---|---|---|
| R1 | n8n workflow capturing inquiries from all three channels | Built. Web form verified end to end; Gmail and WhatsApp partly verified (see §5) |
| R2 | AI step classifying each inquiry as **employer / candidate / spam** and extracting **name, company, role, urgency** | Built with **Gemini**; only the keyword stub has been run (see §5) |
| R3 | Create/update the contact and deal in **HubSpot with no duplicates** | Built; verified against a HubSpot mock only |
| R4 | **Slack alert** to sales for high-priority employer leads | Built; only verified that it is attempted (dev token is fake) |
| R5 | A **drafted first reply saved for human approval** before sending | Built (review page + n8n "Send reply") |
| R6 | **Error handling and a log of failed runs** | Built (n8n error workflow → service failure log + Slack #ops) |

Deliverables: a working workflow on the client's **self-hosted n8n**, the **workflow export
(JSON)** with a **short setup document**, and a **10-minute walkthrough video**. The JSON export
and setup document exist (`n8n/workflows/`, `README.md`); the video and the client deployment
are not done.

### Decisions made with the user (don't reverse without asking)

- **n8n does the plumbing; a Python service does the thinking.** n8n owns the triggers, HubSpot
  writes, Slack posts and message sending, and holds every channel/CRM credential. The FastAPI
  service does classification, dedupe, payload building, drafts, the review page and the failure log.
- **AI provider: Google Gemini** (via `google-genai`). An earlier Claude version was replaced at
  the user's request.
- **Email: Gmail** (OAuth via n8n's Gmail nodes). IMAP/SMTP were removed at the user's request.
  For testing the user connects a **personal Gmail** account.
- **Drafts are reviewed on the service's `/review` page**, not saved as drafts inside Gmail.
  Saving them as Gmail drafts was offered and not chosen.

## 2. Architecture

```
n8n (client's instance; local: docker compose)          intake service (FastAPI, this repo)
─────────────────────────────────────────────           ───────────────────────────────────
Intake: Website form  (Webhook)        ─┐
Intake: Gmail         (Gmail Trigger)  ─┼─ POST /v1/intake/{webform|gmail|whatsapp} ─► store once (source, external_id)
Intake: WhatsApp      (WhatsApp Trigger)┘      ◄── {items: [routing plan, ...]}          classify (Gemini) → draft → plan
   split items → keep route employer/candidate
   → Execute "Route inquiry" (one run per inquiry)
Route inquiry: HubSpot search/create contact → company → open deal → note
   → POST {callback_url} (/v1/inquiries/{id}/routed)  ──────────────────────────────► mark routed (redeliveries → "skip")
   → Slack #sales if plan.alert
Route inquiry also has a webhook trigger  ◄──────────────────────────────────────────  reviewer resolves a low-confidence inquiry
Send reply (webhook): Gmail reply-in-thread | new Gmail | WhatsApp  ◄────────────────  reviewer approves a draft on /review
Error handler (errorWorkflow of all the above) → POST /v1/failures + Slack #ops ─────► failure log
```

Key ideas:
- **The service builds the HubSpot payloads** (`routing.py`): search bodies, properties, deal name,
  note HTML and association type IDs. n8n nodes just pass them through. Logic stays unit-tested in
  Python; n8n stays simple.
- **Idempotency.** `inquiries (source, external_id)` is unique. External IDs are: the WhatsApp
  message id, the Gmail message id, or the form's submission id / content hash. A message is
  classified at most once. After n8n calls the `routed` callback, a redelivery returns
  `route: "skip"`. Until then it is routed again, which is safe because every HubSpot write is
  search-first.
- **HubSpot dedupe rules.**
  - Contact: matched by email, else phone/mobilephone. Existing contacts are only filled in
    ("Fill blanks only" node), never overwritten.
  - Company: matched by email domain (free-mail domains ignored), else name.
  - Deal: an open deal in the configured pipeline associated with the contact is reused (a note
    is added); a new deal is created only if there is none.
- **Low confidence** (< `REVIEW_CONFIDENCE_THRESHOLD`, default 0.6): status `review`, nothing
  goes to HubSpot until a person picks the type on `/review`. The service then calls n8n's
  "Route inquiry" webhook.
- **Replies.** Email inquiries are answered with Gmail's *reply* operation, in the same thread,
  using the Gmail message id stored as `inquiries.thread_ref`. Web form leads get a new email.
  WhatsApp goes through the WhatsApp node.

Inquiry status: `received → classified → routed`, or `review`, or `failed` (classification failed;
retry button on `/review`). Spam goes straight to `routed`.

## 3. Repository map

| Path | What |
|---|---|
| `src/recruit_intake/main.py` | App factory, lifespan, `/health`, startup warnings for missing config |
| `src/recruit_intake/config.py` | All settings (env / `.env`). Channel, HubSpot and Slack secrets are **not** here; they live in n8n |
| `src/recruit_intake/classifier.py` | `GeminiClassifier` (JSON-schema output, retries) and `StubClassifier` (keyword heuristic for dev) |
| `src/recruit_intake/prompts/classify_extract.md` | The classification / extraction / draft-reply prompt |
| `src/recruit_intake/schemas.py` | `NormalizedInquiry`, `Classification` (the model's output schema), API models |
| `src/recruit_intake/intake.py` | Store-once, classify, create draft, review/retry actions |
| `src/recruit_intake/routing.py` | Builds the routing plan: route, HubSpot payloads, Slack text, callback URL |
| `src/recruit_intake/integrations/` | Channel parsers: `webform.py`, `gmail.py` (n8n Gmail Trigger item), `whatsapp.py` |
| `src/recruit_intake/api/v1.py` | Endpoints n8n calls (`X-API-Key`) |
| `src/recruit_intake/api/admin.py`, `api/review.py`, `templates/review.html` | Reviewer JSON API and the `/review` page (HTTP Basic, CSRF origin check) |
| `src/recruit_intake/n8n.py`, `replies.py` | Service → n8n webhooks (send reply, route reviewed inquiry) |
| `src/recruit_intake/models.py`, `migrations/` | SQLAlchemy models (`inquiries`, `drafts`, `failed_runs`) and Alembic (`0001`) |
| `n8n/build_workflows.py` | **Generates** the six workflow JSON files (stdlib only) |
| `n8n/workflows/*.json` | Generated workflows with **placeholder/default values**: the importable deliverable |
| `devtools/n8n_dev_setup.py` | Imports credentials + workflows into the local n8n and publishes them |
| `devtools/e2e_check.py` | 8 end-to-end scenarios through the real local n8n |
| `devtools/hubspot_mock.py`, `fake_hubspot.py` | In-memory HubSpot CRM API stand-in (dev profile) |
| `tests/` | Unit tests: channels, `/v1` API, review actions, workflow structure |

## 4. Working on it

```bash
uv sync
uv run pytest                      # 43 tests, no network
uv run ruff check . && uv run ruff format .

# full local stack: Postgres 17, service :8000, n8n 3.4.1 :5678, HubSpot mock :8090 (dev profile)
docker compose --profile dev up -d --build
uv run python devtools/n8n_dev_setup.py   # starts n8n if needed, imports creds + workflows, publishes
uv run python devtools/e2e_check.py       # needs AI_PROVIDER=stub, HUBSPOT_API_BASE=http://hubspot-mock:8000
uv run python devtools/e2e_check.py --gmail-to you@example.com   # step 7 sends a real Gmail reply

uv run recruit-intake try-classifier tests/fixtures/inquiries.json   # 11 real Gemini calls
uv run alembic revision --autogenerate -m "..."                      # after model changes
```

### Rules and gotchas

- **Never hand-edit `n8n/workflows/*.json`.** Edit `n8n/build_workflows.py`, then run
  `python3 n8n/build_workflows.py`. `tests/test_workflows.py` fails if the committed JSON is
  stale, if a connection or `$('Node')` reference points at a missing node, or if a credential ID
  is unknown. Renaming a node means updating every Code-node reference to it.
- **Committed workflows hold defaults only.** `n8n_dev_setup.py` builds into `.build/n8n-workflows/`
  (gitignored) because dev builds contain personal values such as the WhatsApp phone number ID.
- **The n8n version is pinned to 3.4.1** (`N8N_VERSION`). Node parameter names and versions were
  taken from `n8n export:nodes` in that image, and node behaviour from its source. Re-check before
  bumping. Things specific to this version:
  - publish with `n8n publish:workflow` (`update:workflow` is deprecated);
  - a workflow can't be published before the sub-workflows it calls, so the order is
    **Error handler → Route inquiry → Send reply → intakes**;
  - a workflow can't be published if one of its credentials doesn't exist, so "Send reply" needs
    a WhatsApp credential, even a placeholder;
  - `import:credentials` accepts unencrypted `data`;
  - `N8N_WEBHOOK_URL` replaces the deprecated `WEBHOOK_URL`;
  - Postgres < 17 only gets "compatibility support".
- **Credential IDs are fixed** (see `CRED` in `build_workflows.py`) so imported workflows link to
  them. On the client's instance the credentials are created in the UI, and red nodes are re-pointed.
- **Never overwrite a signed-in Gmail credential.** `n8n_dev_setup.py` re-imports it only while it
  has no `oauthTokenData`; a re-import would wipe the Google token.
- **Gmail Trigger** must have *Simplify* off: the service needs the full parsed message, and
  `parse_gmail` rejects simplified items with 422. It uses `readStatus: both` and a query that
  excludes the Promotions/Social/Updates/Forums tabs. Newsletters (`List-Unsubscribe`/`List-Id`),
  auto-replies and the inbox's own mail (`INBOX_ADDRESS`) are dropped.
- **WhatsApp Trigger** registers its own webhook on the Meta app given by the trigger credential
  (App ID/secret) when published. It verifies Meta's signature and uses the node ID as the verify
  token. **One webhook per Meta app.** Meta only delivers messages to apps **subscribed to the
  WhatsApp Business Account** (`POST <waba-id>/subscribed_apps`), so the trigger credential must
  be for that same app.
- **Secrets**: never print `.env` values, tokens or app secrets in logs, commits or chat. Check
  presence only. `.env` is gitignored.
- The dev Slack token is fake on purpose. Slack steps fail and exercise the error workflow.

### Configuration

Service settings are in `.env.example`. The groups are: core secrets (`SERVICE_API_KEY`,
`ADMIN_TOKEN`, `WEBFORM_SECRET`, `N8N_WEBHOOK_SECRET`), n8n URLs, AI (`AI_PROVIDER=gemini|stub`,
`GEMINI_API_KEY`, `GEMINI_MODEL`, default `gemini-3.8-flash`), HubSpot payload settings (pipeline,
stage, portal, optional contact-type property), Gmail OAuth client (dev setup only), and local
WhatsApp testing (`N8N_PUBLIC_URL`, `META_APP_ID/SECRET`, `WHATSAPP_*`).

## 5. Current state (as of 2026-12-02)

**Verified**
- 43 unit tests pass.
- `e2e_check.py` passes all 8 scenarios against a real local n8n 3.4.1 with the stub classifier
  and the HubSpot mock: urgent employer, duplicate redelivery, employer follow-up (note on the
  existing deal, no new records), candidate, spam, low-confidence → review → routed, draft approval
  → "Send reply" → Gmail node, and a bad form secret → logged failure.
- Gmail OAuth client imported. The user received Gmail-triggered executions, and "Send reply"
  succeeded on 2026-12-01.

**Not yet verified**
- **Gemini:** never called. The local `.env` still has `AI_PROVIDER=stub` (a key is set). The
  default model name comes from the `google-genai` SDK's own examples; confirm it on the client's key.
- **Real HubSpot and Slack:** only the mock and a fake token. HubSpot association type IDs
  (279/280/3/341/202/190/214) and the `associations.contact` deal-search filter come from
  HubSpot's documentation.
- **WhatsApp end to end.** Status on 2026-12-02:
  - A Meta app ("kala-messaging") and a test number (ending 0288) exist; a long-lived system user
    token was recommended.
  - n8n registered its webhook on the **test app "kala-messaging - Test1"** because `.env`
    `META_APP_ID/SECRET` pointed there. The WhatsApp account is subscribed to the **main app**, so
    no messages reached n8n.
  - Fix in progress: put the main app's App ID/secret in `.env`, then re-run `n8n_dev_setup.py`.
    The local test uses a cloudflared quick tunnel (`N8N_PUBLIC_URL`), whose URL changes on restart.

**Known limitations**
- WhatsApp free-text replies only work within 24 h of the customer's last message.
- A Gmail OAuth app in *Testing* with an External user type expires the sign-in after 7 days.
- Two truly concurrent deliveries of the same message before the `routed` callback could both
  create HubSpot records (search-then-create race). Unlikely at ~40/day.
- The error workflow can't attach an inquiry ID to n8n failures; the log links to the n8n execution.

## 6. Open work

1. Finish WhatsApp: main app credentials, re-register, message the test number, approve a reply.
2. Run the classifier on Gemini (`AI_PROVIDER=gemini`, `try-classifier`) and tune the prompt on real samples.
3. Test against a HubSpot developer account (pipeline/stage IDs, associations, deal reuse) and a real Slack bot.
4. Client deployment: deploy the service (HTTPS, Postgres), generate the workflows with the
   client's values (`build_workflows.py --service-url ... --gmail-sender-name ... --whatsapp-phone-number-id ...`),
   create the credentials in their n8n, publish in order, point the website form at the webhook.
5. Production WhatsApp: real business number, permanent system user token, app subscribed to the account.
6. Deliverables: tidy the setup document, record the 10-minute walkthrough video.
7. Nothing is committed yet (`git` has no commits). Make the first commit when the user asks.
