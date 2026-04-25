# Job Search Workflow

Auto-collect LinkedIn job postings and automatically score them — no copy-pasting, no API key.

This project fully automates your job search workflow:

1. **Playwright Scraper** — opens LinkedIn with your saved login, scrapes job cards + full descriptions, saves to `data/jobs.csv`
2. **Codex CLI Scoring** *(recommended)* — connects to the official OpenAI Codex CLI over stdio JSON-RPC, scores jobs in batches using your ChatGPT subscription
3. **ChatGPT API Scoring** *(fallback)* — calls the ChatGPT backend API directly using a saved bearer token
4. **ChatGPT Browser Scoring** *(last resort)* — drives a real Chrome window via Playwright to submit prompts and scrape responses

See [APPROACHES.md](APPROACHES.md) for a detailed comparison of all three scoring strategies.

---

**Features**

**Scraper**
- Handles LinkedIn's split-pane UI (left card list, right description panel)
- Expands hidden "…more" sections for full job descriptions
- Handles both search results and "similar jobs" page layouts
- Detects and skips jobs that explicitly state no visa sponsorship
- Saves clean structured CSV: `job_id, title, company, location, description, linkedin_url`

**Codex CLI Scorer** *(recommended)*
- No API key — uses only your ChatGPT/OpenAI subscription via the official `codex` CLI
- Communicates via JSON-RPC 2.0 over stdio (stable, not a scrape)
- 2 concurrent workers, batches of 20 jobs
- Streams response text from `item/agentMessage/delta` notifications
- Crash-safe resume — picks up where it left off
- Per-batch timing output to tune workers and batch size

**ChatGPT API Scorer** *(fallback)*
- Calls `chatgpt.com/backend-api` directly using a saved bearer token
- ~4× faster than browser automation
- Retry with backoff on 429; automatic token refresh on 401
- Breaks if the undocumented endpoint changes or Cloudflare updates

**ChatGPT Browser Scorer** *(last resort)*
- Drives real Chrome via Playwright — hardest to break by API changes
- Slower (batches of 5) and more fragile to UI changes

---

**Project Structure**

```
job-search/
├── main.py                      # LinkedIn scraper entry point
├── linkedin_scraper.py          # Scraping loop (search + similar pages)
├── parsers.py                   # Card + description DOM parsing
├── save_state.py                # Save LinkedIn login session (one-time)
│
├── codex_scorer.py              # Scoring orchestrator (all three modes share this)
├── codex_cli.py                 # Codex CLI stdio JSON-RPC client (recommended)
├── chatgpt_api.py               # ChatGPT backend API client (fallback)
├── chatgpt_scorer.py            # Browser scoring orchestrator (last resort)
├── chatgpt_interaction.py       # Playwright helpers for ChatGPT UI
├── save_chatgpt_state.py        # Save ChatGPT login session + bearer token (one-time)
│
├── config.py                    # All configuration constants + resume/prompt
├── storage.py                   # CSV/JSON persistence helpers
├── reset.py                     # Reset data for a fresh search
│
├── state/
│   ├── linkedin_state.json
│   ├── chatgpt_state.json
│   ├── linkedin_jobs_progress.json
│   ├── chatgpt_scoring_progress.json
│   └── codex_scoring_progress.json
│
├── data/
│   ├── jobs.csv                     # Raw scraped jobs
│   ├── codex_scored_all.csv         # Combined scores
│   ├── jobs_YYYYMMDD.csv            # Final merged output
│   ├── codex_scored_batches/        # Per-batch scores
│   └── scored_batches/              # Browser scorer batches (fallback)
│
├── README.md
├── APPROACHES.md                    # Technical comparison of all three scoring approaches
├── pyproject.toml
└── uv.lock
```

---

**Installation**

1. Clone the project

```bash
git clone <your-repo-url>
cd job-search
```

2. Install Python dependencies

```bash
uv sync
playwright install
```

3. Install the Codex CLI (for the recommended scorer)

```bash
npm install -g @openai/codex
codex login
```

---

**Step 1 — Save your LinkedIn login session**

```bash
python save_state.py
```

A Chrome window opens. Log in to LinkedIn → wait for your feed → press Enter.
Saves `state/linkedin_state.json`.

---

**Step 2 — Scrape jobs**

```bash
python main.py
```

Navigates LinkedIn job search results, clicks each card, expands descriptions, saves `data/jobs.csv`.

---

**Step 3 — Score jobs**

**Recommended — Codex CLI**

No extra setup if you ran `codex login` above.

```bash
python codex_scorer.py
```

**Fallback — ChatGPT API**

First, save your ChatGPT session (one-time):

```bash
python save_chatgpt_state.py
```

Then swap the import in `codex_scorer.py`:

```python
# Change this line:
from codex_cli import score_batch, close_client
# To:
from chatgpt_api import score_batch
close_client = lambda: None
```

Then run: `python codex_scorer.py`

**Last resort — Browser automation**

```bash
python save_chatgpt_state.py   # if not done already
python chatgpt_scorer.py
```

---

**Tuning performance** (edit `config.py`)

| Constant | Default | Effect |
|---|---|---|
| `CODEX_BATCH_SIZE` | `20` | Jobs per call — increase if responses look good |
| `CODEX_MAX_WORKERS` | `2` | Concurrent threads — increase if no errors |
| `CODEX_INTER_BATCH_DELAY` | `(2, 5)` | Seconds between batches |

---

**Scored output**

```
id,fit_score,recommendation,notes
1,8.5,"Strong fit — Azure + PySpark match","Your Databricks experience aligns..."
3,2.0,"Skip — requires 7+ years","Senior role expecting staff-level experience..."
```

| Column | Meaning |
|---|---|
| `id` | Job ID from input CSV |
| `fit_score` | 0.0–10.0 compatibility rating |
| `recommendation` | Short verdict |
| `notes` | Detailed explanation |

---

**Starting a new search**

```bash
python reset.py          # clears data/ + progress, keeps login sessions
python reset.py --all    # also clears login sessions (you'll need to re-login)

python main.py
python codex_scorer.py
```

---

**Resume / prompt**

Your resume lives inside the `PROMPT` template in `config.py`. Both scorers use it.
Update it whenever you gain new skills — it directly impacts score accuracy.
