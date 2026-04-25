# Copy this file to config.py and fill in your own values.
# config.py is gitignored — never commit your real resume or LinkedIn URL.

# ── LinkedIn scraper ──────────────────────────────────────────────────────────

# Paste your LinkedIn job search URL here.
# Example: go to LinkedIn Jobs, apply your filters, then copy the URL from the address bar.
LINKEDIN_SEARCH_URL = "https://www.linkedin.com/jobs/search-results/?keywords=Data+Engineer&f_TPR=r86400"

STATE_FILE = "state/linkedin_state.json"   # Playwright saved session (run save_state.py)
CHECKPOINT_CSV = "data/jobs.csv"           # Scraped jobs (appended as we go)
PROGRESS_FILE = "state/linkedin_jobs_progress.json"
OUTPUT_XLSX = "data/linkedin_jobs_raw.xlsx"

VIEWPORT = {"width": 1600, "height": 900}
HEADLESS = False
MAX_JOBS = 200  # Stop after this many jobs (None = no limit)


# ── AI scoring prompt ─────────────────────────────────────────────────────────
#
# Replace the placeholder sections below with your actual resume content.
# This prompt is sent to the AI model for every batch of jobs.

PROMPT = """
Please evaluate the job fitness based on the job description and my profile.

Here is my profile:

SKILLS
- Data Engineering: [list your key technical skills here]
- Cloud & Infrastructure: [list cloud platforms and tools]
- ML & AI Tools: [list any ML/AI tools if applicable]
- Other Tools: [other relevant tools and platforms]

EDUCATION
B.S., [Your Degree] — [Your University], [Graduation Month Year]

EXPERIENCE
[Job Title] — [Company], [City, State]  ([Start Date] – [End Date])
- [Bullet point describing your work]
- [Bullet point describing your work]

[Job Title] — [Company], [City, State]  ([Start Date] – [End Date])
- [Bullet point describing your work]

PROJECTS
[Project Name]
- [What you built and the tech stack]

Here is a CSV with {batch_size} jobs. Treat internships as NOT eligible:
{jobs_csv}

For each job, return ONLY a raw CSV block (no explanation, no markdown, no download link) with columns: id, fit_score, recommendation, notes.
Explanation: id (the id column from the input CSV), fit_score (range 0.0-10.0, how likely I would be a fit), recommendation (why fit or not fit, or resume improvements — very important), notes (longer explanation for the score).
Output the CSV starting with the header line. Nothing else.
"""


# ── ChatGPT browser scoring (last resort) ─────────────────────────────────────

CHATGPT_STATE_FILE = "state/chatgpt_state.json"
CHATGPT_PROGRESS_FILE = "state/chatgpt_scoring_progress.json"
CHATGPT_URL = "https://chatgpt.com"
BATCH_SIZE = 5
SCORED_DIR = "data/scored_batches"
FINAL_SCORED_CSV = "data/chatgpt_scored_all.csv"
INTER_BATCH_DELAY = (10, 20)


# ── Codex CLI / API scoring (recommended) ────────────────────────────────────

# Model served by the Codex CLI — leave as-is unless you know what you're changing.
CODEX_MODEL = "gpt-4o"

# Only used by the backend-API fallback (chatgpt_api.py), not the CLI approach.
CODEX_BASE_URL = "https://chatgpt.com/backend-api"
CODEX_AUTH_URL = "https://chatgpt.com/api/auth/session"

CODEX_BATCH_SIZE = 20       # Jobs per API/CLI call
CODEX_MAX_WORKERS = 2       # Concurrent workers — increase if stable, decrease if errors
CODEX_PROGRESS_FILE = "state/codex_scoring_progress.json"
CODEX_SCORED_DIR = "data/codex_scored_batches"
CODEX_FINAL_SCORED_CSV = "data/codex_scored_all.csv"
CODEX_INTER_BATCH_DELAY = (2, 5)  # Seconds between batches (min, max)
