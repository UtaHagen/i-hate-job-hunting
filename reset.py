"""
Reset data files for a fresh search.

Usage:
    python reset.py          # clears data + progress, keeps jobs_YYYYMMDD.csv files
    python reset.py --all    # also clears login sessions (you'll need to re-login)
"""

import argparse
import glob
import os
import shutil


DATA_DIR = "data"
STATE_DIR = "state"

PROGRESS_FILES = [
    os.path.join(STATE_DIR, "linkedin_jobs_progress.json"),
    os.path.join(STATE_DIR, "chatgpt_scoring_progress.json"),
]

SESSION_FILES = [
    os.path.join(STATE_DIR, "linkedin_state.json"),
    os.path.join(STATE_DIR, "chatgpt_state.json"),
]


def main():
    parser = argparse.ArgumentParser(description="Reset data for a fresh job search.")
    parser.add_argument(
        "--all",
        action="store_true",
        help="Also clear login sessions (you will need to re-login)",
    )
    args = parser.parse_args()

    # Clear data directory but preserve jobs_YYYYMMDD.csv files
    if os.path.exists(DATA_DIR):
        # Find files to keep (jobs_YYYYMMDD.csv and pipeline logs)
        keep_patterns = [
            os.path.join(DATA_DIR, "jobs_*.csv"),
            os.path.join(DATA_DIR, "pipeline_*.log"),
        ]
        keep_files = set()
        for pattern in keep_patterns:
            keep_files.update(glob.glob(pattern))

        if keep_files:
            print(f"Preserving: {', '.join(os.path.basename(f) for f in sorted(keep_files))}")

        # Remove everything except kept files
        for item in os.listdir(DATA_DIR):
            item_path = os.path.join(DATA_DIR, item)
            if item_path in keep_files:
                continue
            if os.path.isdir(item_path):
                shutil.rmtree(item_path)
                print(f"  Removed {item_path}/")
            else:
                os.remove(item_path)
                print(f"  Removed {item_path}")
    else:
        print(f"{DATA_DIR}/ already clean.")

    # Clear progress files
    for f in PROGRESS_FILES:
        if os.path.exists(f):
            os.remove(f)
            print(f"  Removed {f}")

    # Optionally clear login sessions
    if args.all:
        for f in SESSION_FILES:
            if os.path.exists(f):
                os.remove(f)
                print(f"  Removed {f}")
        print("\nFull reset done. Run save_state.py and save_chatgpt_state.py to re-login.")
    else:
        print("\nReset done. Login sessions kept. Ready for a new search.")


if __name__ == "__main__":
    main()
