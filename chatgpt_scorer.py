import csv
import io
import math
import os
import random
import time
from datetime import datetime

from config import (
    CHECKPOINT_CSV,
    PROMPT,
    CHATGPT_PROGRESS_FILE,
    BATCH_SIZE,
    SCORED_DIR,
    FINAL_SCORED_CSV,
    INTER_BATCH_DELAY,
)
from storage import load_progress, save_progress
from chatgpt_interaction import (
    open_chatgpt_with_state,
    navigate_to_new_chat,
    send_message,
    wait_for_response_complete,
    detect_and_download_csv,
    check_session_valid,
)

MAX_RETRIES = 2


def read_jobs_csv(csv_path: str) -> tuple:
    """Read jobs CSV and return (rows_as_dicts, fieldnames)."""
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"{csv_path} not found. Run the scraper first.")

    with open(csv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)

    if not rows:
        raise ValueError(f"{csv_path} has no data rows.")

    if "job_id" not in [f.strip().lower() for f in fieldnames]:
        print(f"Warning: 'job_id' column not found. Columns: {fieldnames}")

    return rows, fieldnames


def rows_to_csv_string(fieldnames: list, rows: list) -> str:
    """Convert a list of row dicts back into a CSV string."""
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return output.getvalue()


def split_into_batches(rows: list, fieldnames: list, batch_size: int) -> list:
    """Split rows into batches, each as a CSV string with header."""
    total = len(rows)
    num_batches = math.ceil(total / batch_size)
    batches = []

    for i in range(num_batches):
        start = i * batch_size
        end = min(start + batch_size, total)
        batch_rows = rows[start:end]
        batch_csv = rows_to_csv_string(fieldnames, batch_rows)
        batches.append(batch_csv)

    return batches


def build_prompt(batch_csv: str, batch_number: int) -> str:
    """Substitute batch data into the PROMPT template."""
    return PROMPT.format(jobs_csv=batch_csv, batch_number=batch_number, batch_size=BATCH_SIZE)


EXPECTED_FIELDS = ["id", "fit_score", "recommendation", "notes"]


def combine_scored_csvs(scored_dir: str, output_path: str) -> None:
    """Combine all scored_*.csv files into one final CSV."""
    all_rows = []

    # Sort by batch number for consistent ordering
    files = sorted(
        [
            f
            for f in os.listdir(scored_dir)
            if f.startswith("scored_") and f.endswith(".csv")
        ],
        key=lambda x: int(x.replace("scored_", "").replace(".csv", "")),
    )

    if not files:
        print("No scored CSV files found to combine.")
        return

    for fname in files:
        fpath = os.path.join(scored_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                batch_rows = list(reader)

            if not batch_rows:
                print(f"  Skipping {fname}: no data rows")
                continue

            # Normalize field names (strip whitespace) and remap rows
            for row in batch_rows:
                cleaned = {k.strip(): v for k, v in row.items()}
                all_rows.append(cleaned)

        except Exception as e:
            print(f"  Warning: Could not read {fname}: {e}")

    if not all_rows:
        print("No scored data to combine.")
        return

    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=EXPECTED_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in all_rows:
            writer.writerow(row)

    print(f"Combined {len(all_rows)} rows from {len(files)} batches into {output_path}")


def merge_jobs_with_scores(jobs_csv: str, scored_csv: str) -> str:
    """Left join jobs.csv with scored CSV on job_id=id. Save as jobs_YYYYMMDD.csv."""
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

    # Merge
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


def main():
    print("=== ChatGPT Job Scorer ===\n")

    # 1. Read and split jobs
    print(f"Reading jobs from {CHECKPOINT_CSV}...")
    rows, fieldnames = read_jobs_csv(CHECKPOINT_CSV)
    total_jobs = len(rows)
    batches = split_into_batches(rows, fieldnames, BATCH_SIZE)
    total_batches = len(batches)
    print(f"Found {total_jobs} jobs -> {total_batches} batches of {BATCH_SIZE}\n")

    # 2. Load progress
    progress = load_progress(CHATGPT_PROGRESS_FILE)
    completed_batches = progress.get("completed_batches", [])
    if completed_batches:
        print(
            f"Resuming: {len(completed_batches)} batches already completed: {completed_batches}"
        )

    # 3. Open browser
    print("Launching browser with saved ChatGPT session...")
    browser, context, page = open_chatgpt_with_state()

    try:
        # Verify session
        if not check_session_valid(page):
            print(
                "ERROR: ChatGPT session expired. Run save_chatgpt_state.py to re-login."
            )
            save_progress(
                CHATGPT_PROGRESS_FILE, {"completed_batches": completed_batches}
            )
            return

        # 4. Process each batch
        for batch_idx in range(1, total_batches + 1):
            if batch_idx in completed_batches:
                print(
                    f"\n[Batch {batch_idx}/{total_batches}] Already completed, skipping."
                )
                continue

            print(f"\n{'=' * 50}")
            print(f"[Batch {batch_idx}/{total_batches}] Processing...")
            print(f"{'=' * 50}")

            batch_csv = batches[batch_idx - 1]
            success = False

            for retry in range(MAX_RETRIES + 1):
                try:
                    if retry > 0:
                        print(f"  Retry {retry}/{MAX_RETRIES}...")

                    # Check session before each batch
                    if not check_session_valid(page):
                        print(
                            "ERROR: Session expired mid-run. Saving progress and exiting."
                        )
                        save_progress(
                            CHATGPT_PROGRESS_FILE,
                            {"completed_batches": completed_batches},
                        )
                        return

                    # Navigate to new chat
                    print("  Opening new chat...")
                    navigate_to_new_chat(page)

                    # Build and send prompt
                    prompt = build_prompt(batch_csv, batch_idx)
                    print(f"  Sending prompt ({len(prompt)} chars)...")
                    send_message(page, prompt)

                    # Wait for response
                    print("  Waiting for ChatGPT response...")
                    response_text = wait_for_response_complete(page)
                    print(f"  Response received ({len(response_text)} chars)")

                    # Download/extract CSV
                    print("  Looking for CSV in response...")
                    csv_path = detect_and_download_csv(
                        page, context, batch_idx, SCORED_DIR
                    )

                    if not csv_path:
                        # Follow up in the same chat asking for a downloadable CSV
                        print(
                            "  No CSV found. Asking ChatGPT to generate downloadable CSV..."
                        )
                        send_message(
                            page,
                            "Please generate a downloadable CSV file for the scored results.",
                        )
                        response_text = wait_for_response_complete(page)
                        print(
                            f"  Follow-up response received ({len(response_text)} chars)"
                        )
                        csv_path = detect_and_download_csv(
                            page, context, batch_idx, SCORED_DIR
                        )

                    if csv_path:
                        print(f"  Saved scored CSV: {csv_path}")
                        success = True
                    else:
                        print("  Warning: Could not extract CSV after follow-up.")
                        if retry < MAX_RETRIES:
                            continue
                        print("  Skipping batch after max retries.")

                    break

                except Exception as e:
                    print(f"  Error processing batch {batch_idx}: {e}")
                    if retry < MAX_RETRIES:
                        print("  Will retry in 5 seconds...")
                        time.sleep(5)
                    else:
                        print(
                            f"  Skipping batch {batch_idx} after {MAX_RETRIES} retries."
                        )

            if success:
                completed_batches.append(batch_idx)
                save_progress(
                    CHATGPT_PROGRESS_FILE,
                    {"completed_batches": completed_batches},
                )
                print(
                    f"  Progress saved ({len(completed_batches)}/{total_batches} complete)"
                )

            # Delay between batches
            if batch_idx < total_batches:
                delay = random.uniform(*INTER_BATCH_DELAY)
                print(f"  Waiting {delay:.1f}s before next batch...")
                time.sleep(delay)

        # 5. Combine all scored CSVs
        print(f"\n{'=' * 50}")
        print("Combining scored batches...")
        print(f"{'=' * 50}")
        combine_scored_csvs(SCORED_DIR, FINAL_SCORED_CSV)

        # 6. Merge jobs.csv with scores into jobs_YYYYMMDD.csv
        print(f"\n{'=' * 50}")
        print("Merging jobs with scores...")
        print(f"{'=' * 50}")
        merge_jobs_with_scores(CHECKPOINT_CSV, FINAL_SCORED_CSV)

        print(f"\nDone! {len(completed_batches)}/{total_batches} batches scored.")
        if len(completed_batches) < total_batches:
            missing = [
                i for i in range(1, total_batches + 1) if i not in completed_batches
            ]
            print(f"Missing batches: {missing}")
            print("Re-run this script to retry missing batches.")

    finally:
        browser.close()
        print("Browser closed.")


if __name__ == "__main__":
    main()
