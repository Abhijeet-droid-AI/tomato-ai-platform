# Manual setup guide

This file lists every value and resource that only you can add. Everything else is in the
repository. Read the section that matches what you want to do now.

| Section | You need it when |
|---|---|
| [1. Local `.env`](#1-local-env) | Before any real request or the real-provider tests |
| [2. In-app team key](#2-in-app-team-key) | Before the refund agent runs (M8) |
| [3. GitHub settings](#3-github-settings) | Before the first CI run |
| [4. Cloud and domain](#4-cloud-and-domain) | Before Milestone 10 deployment |
| [5. Final submission material](#5-final-submission-material) | Before 27 Dec 2026 |

Rules for all sections:

- Never paste a key into a commit, a screenshot, a document or this chat.
- `.env` is git-ignored. Keep it that way. Run `git status` before every commit.
- Use `127.0.0.1` in connection strings on this Windows host, not `localhost`.

---

## 1. Local `.env`

The file `.env` exists and is complete except for the values below. Open it in an editor and fill
the empty fields. Use `.env.example` as the reference for every field and its meaning.

### 1.1 Required now

| Variable | Current state | What to put | Where to get it |
|---|---|---|---|
| `OPENAI_API_KEY` | **empty** | `sk-...` project key | https://platform.openai.com/api-keys → Create new secret key |
| `GEMINI_API_KEY` | **empty** | `AIza...` key | https://aistudio.google.com/apikey → Create API key |
| `ENABLE_EVAL_HOOKS` | `false` | `true` for evaluation | Your decision. See the warning below |

After you edit `.env`:

```bash
docker compose up -d --force-recreate gateway control-plane
uv run pytest tests/integration/real_provider -m real_provider -q
```

The second command runs the 4 tests that skip today. Tell me the result, and I will update
`PROGRESS.md` from "skipped" to "verified".

**OpenAI key checklist:**

1. The account needs a payment method and a small credit balance. A key with no balance returns
   `429 insufficient_quota`, and the gateway will treat that as a retryable provider error.
2. Keep the spend limit low (for example USD 5). Set it at
   https://platform.openai.com/settings/organization/limits.
3. `OPENAI_MODEL=gpt-4o-mini` is already set. Keep it. The pricing table is seeded for this model.

**Gemini key checklist:**

1. Create the key in a Google AI Studio project. The free tier is enough for evaluation.
2. `GEMINI_MODEL=gemini-2.0-flash` is already set. Keep it.

**About `ENABLE_EVAL_HOOKS`:**

- `true` turns on `POST /api/eval/team`, `GET /api/eval/providers` and the `X-Tomato-Chaos` header.
  The evaluator needs these three items, so the final deployment must have `true`.
- `false` makes `/api/eval/*` return `404 eval_hooks_disabled` and ignores the chaos header.
- Risk: anyone who can reach the gateway can mint a team key. Accept this only on a deployment
  that is dedicated to evaluation, which is what the brief asks for.

### 1.2 Check these, then leave them alone

| Variable | Expected value |
|---|---|
| `APP_ENV` | `development` locally, `production` on the server |
| `APP_SECRET_KEY` | already set. Regenerate with `openssl rand -hex 32` only if it leaks |
| `ADMIN_BOOTSTRAP_EMAIL` | already set to `admin@tomato.local`. Change it if you want another address |
| `ADMIN_BOOTSTRAP_PASSWORD` | already set. Log in at the portal with it after `make seed` |
| `APP_BASE_URL` | public URL of the deployment. Update it for M10 |
| `NEXT_PUBLIC_API_BASE_URL` | same public URL. The portal reads this at build time |

The admin account is created once, on the first start, when no admin exists. To change the
password later, change it in the portal, not in `.env`.

### 1.3 Do not fill these by hand

- `DATABASE_URL`, `REDIS_URL`: the compose stack supplies them. Docker service names work inside
  the network (`postgres`, `redis`).
- `POSTGRES_PASSWORD`: the dev stack uses `nexus`. Change it before deployment (see section 4).
- `REFUND_AGENT_API_KEY`: an in-app team key. See section 2.

---

## 2. In-app team key

The refund agent calls the gateway as a normal team. It needs one team key. This key is not from a
vendor. The app mints it.

**When:** after Milestone 4 (admin auth) and Milestone 8 (agent) work.

**How, option A — evaluator hook (needs `ENABLE_EVAL_HOOKS=true`):**

```bash
curl -X POST http://127.0.0.1:8100/api/eval/team \
  -H "Content-Type: application/json" \
  -d '{"rpm": 60, "budget_inr": 500}'
```

**How, option B — admin API (needs your admin login):**

1. Log in to the portal at http://localhost:8090.
2. Go to Teams, create a team named `customer-support`.
3. Copy the key that is shown once.

**Then:**

1. Put the key in `.env` as `REFUND_AGENT_API_KEY=tmx_...`.
2. Keep it server side only. Never put it in `NEXT_PUBLIC_*`.
3. Restart the agent service.

If the key leaks, revoke it in the portal and mint a new one. Never edit the database by hand.

---

## 3. GitHub settings

The pipeline is in `.github/workflows/ci.yml`. It needs no custom secrets: it uses the automatic
`GITHUB_TOKEN`. Three settings still need your action.

| Step | Where | What to do |
|---|---|---|
| 3.1 Enable Actions | Repository → **Actions** tab | If GitHub asks, click **I understand my workflows, go ahead and enable them**. Then push any commit, or open the Actions tab and use **Run workflow** if it is listed |
| 3.2 Allow the secret scan to comment | **Settings → Actions → General → Workflow permissions** | Select **Read and write permissions**. `gitleaks` needs this to report a finding on the pull request |
| 3.3 Protect `main` (recommended) | **Settings → Branches → Add branch protection rule** | Pattern `main`. Turn on **Require status checks to pass** and select the CI jobs after their first run. This stops a broken commit from reaching `main` |

Notes:

- The workflow runs on pushes to `trunk` and `main`, and on pull requests.
- The integration job starts its own Postgres and Redis containers. You do not need to add any
  service or secret for it.
- The first run takes several minutes. The Docker job builds both images.
- If the frontend job fails on `npx prettier --check .`, tell me. It is a formatting issue in the
  repository, not a settings issue.

Optional, for the model keys: **Settings → Secrets and variables → Actions → New repository
secret**, add `OPENAI_API_KEY` and `GEMINI_API_KEY`. Use this only if you later add a job that
calls the real providers. The current pipeline does not read them.

---

## 4. Cloud and domain

Needed for Milestone 10. The approved target is one AWS EC2 `t3.small`. I cannot create accounts,
accept billing terms, buy a domain or receive email for you.

### 4.1 Accounts and permissions

| Item | Detail |
|---|---|
| AWS account | With a payment method. `t3.small` in `ap-south-1` costs about USD 15–17 per month on demand |
| IAM user for deployment | Attach `AmazonEC2FullAccess` for setup. Replace it with a scoped policy after the instance exists. Create an access key only if you will use the AWS CLI |
| Region | Use one region for everything. `ap-south-1` (Mumbai) gives the lowest latency from India |

### 4.2 Instance

1. Launch one instance: Ubuntu 24.04 LTS, `t3.small` (2 vCPU, 2 GB RAM), 20 GB gp3.
2. Create or select an SSH key pair. Download the `.pem` file and keep it outside the repository.
   The `.pem` pattern is git-ignored, but that is not a reason to store it here.
3. Security group inbound rules, and nothing else:

| Port | Source | Why |
|---|---|---|
| 22 | Your IP only | SSH |
| 80 | `0.0.0.0/0`, `::/0` | HTTP, used for the certificate challenge and the redirect |
| 443 | `0.0.0.0/0`, `::/0` | HTTPS |

4. Do not open 5432, 6379, 8000, 8100 or 8101. The production overlay publishes only Nginx.
5. Allocate an Elastic IP and attach it. Without it, the public IP changes on every stop and start,
   and the DNS record breaks.

### 4.3 Domain and TLS

1. Buy or reuse a domain. Any registrar works.
2. Create a DNS `A` record, for example `nexus.yourdomain.com` → the Elastic IP. Wait for it to
   resolve (`nslookup nexus.yourdomain.com`).
3. On the instance, install certbot and request a certificate:

```bash
sudo apt-get update && sudo apt-get install -y certbot
sudo certbot certonly --standalone -d nexus.yourdomain.com --agree-tos -m you@example.com
```

4. The production compose file mounts `/etc/letsencrypt` read-only. That path must exist on the
   host before `docker compose up`.
5. Renewal: `sudo certbot renew` runs from the system timer. The Nginx container needs a reload
   after a renewal. Add that to the runbook, or tell me and I will script it.

### 4.4 Server `.env`

Create `.env` on the server from `.env.example`, then change these values:

| Variable | Server value |
|---|---|
| `APP_ENV` | `production` |
| `APP_SECRET_KEY` | new value, `openssl rand -hex 32`. Production refuses to boot with fewer than 32 characters |
| `APP_BASE_URL` | `https://nexus.yourdomain.com` |
| `NEXT_PUBLIC_API_BASE_URL` | `https://nexus.yourdomain.com` |
| `CORS_ALLOWED_ORIGINS` | `https://nexus.yourdomain.com` |
| `POSTGRES_PASSWORD` and the password inside `DATABASE_URL` | a new strong value, not `nexus` |
| `ADMIN_BOOTSTRAP_PASSWORD` | a new strong value |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | your real keys |
| `ENABLE_EVAL_HOOKS` | `true` |
| `LOG_FORMAT` | `json` |

Keep `.env` mode `600` on the server (`chmod 600 .env`). Do not copy your local `.env` to the
server: the secret key and the database password must differ.

### 4.5 Other decisions you own

- **Cost guard:** the brief requires the stack to stay up to 31 Jan 2027. Set an AWS budget alert
  (Billing → Budgets) at USD 25. This catches a forgotten instance.
- **Backups:** either a daily `pg_dump` to an S3 bucket, or an EBS snapshot schedule. Say which one
  you want, and I will add the script.
- **Uptime:** optional free check with any uptime service against `/health`. Not required.

---

## 5. Final submission material

| Item | What you must provide |
|---|---|
| Public URL | The HTTPS address above, with the stack running |
| Repo access | `https://github.com/Abhijeet-droid-AI/tomato-ai-platform` must be visible to the evaluator. If it is private, add them as a collaborator |
| Screenshots | I can capture them from the running app. You must confirm the URL first. They go in `docs/screenshots/` |
| Demo team key | Mint one empty-budget-free team for the evaluator, or rely on `POST /api/eval/team` |
| Benchmark numbers | Produced by me in M9 on the target instance. No number goes in the docs before it is measured |
| Personal details | Name, email and any submission-form fields. I will not invent these |

---

## 6. Optional: real embedding model (semantic cache)

The semantic cache works without extra downloads. It uses a small deterministic hashing embedder
when `sentence-transformers` is not installed, and logs `embedding_backend_fallback` at startup.
For better paraphrase matching, install the real model:

```bash
uv add --package nexus-gateway sentence-transformers
# container image: add the same dependency to services/gateway/pyproject.toml, then rebuild
uv run python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"
```

The first command downloads about 90 MB. On the 2 GB deployment target, load it only if memory
allows; the worker and Postgres need the rest. Tell me when it is installed and I will re-run the
semantic-cache tests and record which backend was active.

Alembic: Milestone 5 adds one migration (`request_traces.cache_layer`). Run `make migrate` or
`uv run alembic -c packages/database/alembic.ini upgrade head` after pulling the code.

## 6b. Real 2×2 evaluation run (Milestone 6)

Only you can do this, because it needs paid provider keys.

1. Put `OPENAI_API_KEY` and `GEMINI_API_KEY` in `.env`.
2. Recreate the services that read keys:
   `docker compose up -d --force-recreate gateway eval-runner`
3. Log in to the admin API on `http://127.0.0.1:8101`, then read the dataset id:
   `GET /api/admin/eval/datasets` and take the id of the `refund-resolution` version 1.
4. Create the matrix:
   `POST /api/admin/eval/runs` with
   `{"dataset_version_id": "<id>", "prompt_name": "refund-resolution", "providers": ["openai", "gemini"]}`
5. The runner picks up the 4 runs. Watch them with `GET /api/admin/eval/runs`, then read
   `GET /api/admin/eval/compare?run_ids=<id,id,id,id>`.
6. Send me the four summaries (accuracy, average latency, total cost in INR). I will record them in
   `PROGRESS.md` as the real EV-05 evidence. Without keys the runs stay `blocked`, which is honest
   but is not a comparison result.

## 7. Short checklist

- [ ] `OPENAI_API_KEY` added to `.env`
- [ ] `GEMINI_API_KEY` added to `.env`
- [ ] Real 2×2 evaluation run started, its four summaries sent to me (section 6b)
- [ ] `ENABLE_EVAL_HOOKS=true` where evaluation traffic must work
- [ ] Real-provider tests run and their result passed to me
- [ ] GitHub Actions enabled, write permission granted, `main` protected
- [ ] AWS account, IAM user, `t3.small` instance, Elastic IP
- [ ] Security group limited to 22 (your IP), 80 and 443
- [ ] Domain `A` record and Let's Encrypt certificate
- [ ] Server `.env` with new secrets, `APP_ENV=production`, real keys
- [ ] Postgres password changed from the dev value
- [ ] AWS budget alert set
- [ ] `REFUND_AGENT_API_KEY` minted and added before the agent demo
- [ ] (Optional) `sentence-transformers` installed for the higher-quality semantic cache
- [ ] Repository visible to the evaluator

When an item is done, tell me which one. I will verify it from my side where I can and update
`PROGRESS.md`.
