import csv
import io
import math
import os
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from config import (
    CHECKPOINT_CSV,
    PROMPT,
    CODEX_BATCH_SIZE,
    CODEX_MAX_WORKERS,
    CODEX_PROGRESS_FILE,
    CODEX_SCORED_DIR,
    CODEX_FINAL_SCORED_CSV,
    CODEX_INTER_BATCH_DELAY,
)
from storage import load_progress, save_progress
from codex_cli import score_batch, close_client
from chatgpt_api import parse_csv_from_response

EXPECTED_FIELDS = ["id", "fit_score", "recommendation", "notes"]


# ---------------------------------------------------------------------------
# CSV helpers (shared logic with chatgpt_scorer.py)
# ---------------------------------------------------------------------------

def read_jobs_csv(csv_path: str) -> tuple:
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"{csv_path} not found. Run the scraper first.")
    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)
    if not rows:
        raise ValueError(f"{csv_path} has no data rows.")
    return rows, fieldnames


def rows_to_csv_string(fieldnames: list, rows: list) -> str:
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return output.getvalue()


def split_into_batches(rows: list, fieldnames: list, batch_size: int) -> list:
    total = len(rows)
    batches = []
    for i in range(math.ceil(total / batch_size)):
        batch_rows = rows[i * batch_size : (i + 1) * batch_size]
        batches.append(rows_to_csv_string(fieldnames, batch_rows))
    return batches


def build_prompt(batch_csv: str, batch_size: int) -> str:
    return PROMPT.format(jobs_csv=batch_csv, batch_size=batch_size)


def save_scored_csv(csv_content: str, batch_idx: int, output_dir: str) -> str:
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, f"scored_{batch_idx}.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(csv_content)
    return path


def combine_scored_csvs(scored_dir: str, output_path: str) -> None:
    if not os.path.isdir(scored_dir):
        print(f"No scored batches directory found ({scored_dir}). Nothing to combine.")
        return

    files = sorted(
        [f for f in os.listdir(scored_dir) if f.startswith("scored_") and f.endswith(".csv")],
        key=lambda x: int(x.replace("scored_", "").replace(".csv", "")),
    )
    if not files:
        print("No scored CSV files found to combine.")
        return

    all_rows = []
    for fname in files:
        fpath = os.path.join(scored_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    all_rows.append({k.strip(): v for k, v in row.items()})
        except Exception as e:
            print(f"  Warning: could not read {fname}: {e}")

    if not all_rows:
        print("No scored data to combine.")
        return

    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXPECTED_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in all_rows:
            writer.writerow(row)

    print(f"Combined {len(all_rows)} rows from {len(files)} batches -> {output_path}")


def merge_jobs_with_scores(jobs_csv: str, scored_csv: str) -> str:
    with open(jobs_csv, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        jobs_fields = reader.fieldnames or []
        jobs = list(reader)

    scores_by_id = {}
    score_fields = []
    if os.path.exists(scored_csv):
        with open(scored_csv, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            score_fields = [c for c in (reader.fieldnames or []) if c != "id"]
            for row in reader:
                scores_by_id[row.get("id", "").strip()] = row

    out_fields = jobs_fields + score_fields
    merged = []
    for job in jobs:
        job_id = str(job.get("job_id", "")).strip()
        score_row = scores_by_id.get(job_id, {})
        merged_row = dict(job)
        for col in score_fields:
            merged_row[col] = score_row.get(col, "")
        merged.append(merged_row)

    date_str = datetime.now().strftime("%Y%m%d")
    out_dir = os.path.dirname(jobs_csv) or "."
    out_path = os.path.join(out_dir, f"jobs_{date_str}.csv")

    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=out_fields)
        writer.writeheader()
        for row in merged:
            writer.writerow(row)

    matched = sum(1 for j in jobs if str(j.get("job_id", "")).strip() in scores_by_id)
    print(f"Merged {matched}/{len(jobs)} jobs with scores -> {out_path}")
    return out_path


# ---------------------------------------------------------------------------
# Batch worker (runs in thread pool)
# ---------------------------------------------------------------------------

def _process_batch(batch_idx: int, batch_csv: str) -> tuple[int, bool, float]:
    """Score one batch. Returns (batch_idx, success, elapsed_seconds)."""
    t0 = time.time()
    prompt = build_prompt(batch_csv, len(list(csv.DictReader(io.StringIO(batch_csv)))))
    print(f"  [Batch {batch_idx}] Sending {len(prompt)} chars...")

    try:
        response_text = score_batch(prompt)
        csv_content = parse_csv_from_response(response_text)

        if not csv_content:
            # Ask for a plain retry with explicit instruction
            print(f"  [Batch {batch_idx}] No CSV parsed, retrying with stricter prompt...")
            strict_prompt = prompt + "\n\nIMPORTANT: Output ONLY the CSV, nothing else. Start with the header: id,fit_score,recommendation,notes"
            response_text = score_batch(strict_prompt)
            csv_content = parse_csv_from_response(response_text)

        if csv_content:
            path = save_scored_csv(csv_content, batch_idx, CODEX_SCORED_DIR)
            elapsed = time.time() - t0
            print(f"  [Batch {batch_idx}] Done in {elapsed:.1f}s -> {path}")
            return batch_idx, True, elapsed
        else:
            print(f"  [Batch {batch_idx}] Could not extract CSV after retry. Skipping.")
            return batch_idx, False, time.time() - t0

    except Exception as e:
        print(f"  [Batch {batch_idx}] Error: {e}")
        return batch_idx, False, time.time() - t0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=== Codex Job Scorer ===\n")
    print(f"Workers: {CODEX_MAX_WORKERS}  |  Batch size: {CODEX_BATCH_SIZE}\n")

    rows, fieldnames = read_jobs_csv(CHECKPOINT_CSV)
    total_jobs = len(rows)
    batches = split_into_batches(rows, fieldnames, CODEX_BATCH_SIZE)
    total_batches = len(batches)
    print(f"Found {total_jobs} jobs -> {total_batches} batches of up to {CODEX_BATCH_SIZE}\n")

    progress = load_progress(CODEX_PROGRESS_FILE)
    completed_batches: list = progress.get("completed_batches", [])
    if completed_batches:
        print(f"Resuming: {len(completed_batches)} batches already done: {completed_batches}")

    pending = [i for i in range(1, total_batches + 1) if i not in completed_batches]
    if not pending:
        print("All batches already completed.")
    else:
        print(f"Processing {len(pending)} pending batches with {CODEX_MAX_WORKERS} workers...\n")

    # Timing stats
    batch_times: list[float] = []

    with ThreadPoolExecutor(max_workers=CODEX_MAX_WORKERS) as executor:
        future_map = {
            executor.submit(_process_batch, idx, batches[idx - 1]): idx
            for idx in pending
        }

        for future in as_completed(future_map):
            batch_idx, success, elapsed = future.result()
            batch_times.append(elapsed)

            if success:
                completed_batches.append(batch_idx)
                save_progress(CODEX_PROGRESS_FILE, {"completed_batches": completed_batches})
                print(f"  Progress: {len(completed_batches)}/{total_batches} complete")

            # Polite delay before the next submitted task isn't needed here
            # because the thread pool queues naturally, but we add a small
            # sleep in the worker if we want to rate-limit across workers.
            remaining = [f for f in future_map if not f.done()]
            if remaining:
                delay = random.uniform(*CODEX_INTER_BATCH_DELAY)
                time.sleep(delay)

    # Timing summary
    if batch_times:
        avg = sum(batch_times) / len(batch_times)
        print(f"\nTiming: avg {avg:.1f}s/batch, min {min(batch_times):.1f}s, max {max(batch_times):.1f}s")
        print(f"  (adjust CODEX_MAX_WORKERS or CODEX_BATCH_SIZE based on these numbers)")

    print(f"\n{'=' * 50}")
    print("Combining scored batches...")
    combine_scored_csvs(CODEX_SCORED_DIR, CODEX_FINAL_SCORED_CSV)

    print(f"\n{'=' * 50}")
    print("Merging jobs with scores...")
    merge_jobs_with_scores(CHECKPOINT_CSV, CODEX_FINAL_SCORED_CSV)

    print(f"\nDone! {len(completed_batches)}/{total_batches} batches scored.")
    missing = [i for i in range(1, total_batches + 1) if i not in completed_batches]
    if missing:
        print(f"Missing batches: {missing}")
        print("Re-run codex_scorer.py to retry.")

    close_client()


if __name__ == "__main__":
    main()
