#!/usr/bin/env python3
"""Update the shields.io badge files in the gist: cumulative repo clones and ghcr.io pulls."""

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

from github import Auth, Github, InputFileContent

DEFAULT_REPO = "vroomfondel/zugpferdchen"
IMAGES = ("zugpferdchen/web", "zugpferdchen/kosit")

# The file names have to match the ones initial_setup_github.sh creates.
HISTORY_FILENAME = "zugpferdchen_clone_history.json"
CLONES_BADGE_FILENAME = "zugpferdchen_clone_count.json"
GHCR_BADGE_FILENAME = "zugpferdchen_ghcr_downloads.json"

type History = dict[str, dict[str, int]]


def parse_downloads(html: str) -> int | None:
    """Return the total download count from a GHCR package page, None if the page shape changed."""
    match = re.search(r"Total downloads</span>\s*<h3 title=\"([\d,]+)\"", html)
    return int(match.group(1).replace(",", "")) if match else None


def fetch_ghcr_downloads(owner: str, image: str) -> int | None:
    """Scrape the download count of a public image, GitHub has no API for it."""
    url = f"https://github.com/users/{owner}/packages/container/package/{urllib.parse.quote(image, safe='')}"
    req = urllib.request.Request(url, headers={"User-Agent": "update_badge.py"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            html = resp.read().decode("utf-8", "replace")
    except OSError as exc:
        print(f"Error fetching the GHCR page of {image}: {exc}")
        return None

    downloads = parse_downloads(html)
    if downloads is None:
        print(f"Could not parse the download count of {image}, layout changed?")
    return downloads


def parse_history(content: str) -> History:
    """Parse the stored clone history.

    Raises:
        RuntimeError: If the history is unreadable. Starting fresh would overwrite the stored total.
    """
    try:
        loaded: object = json.loads(content)
    except ValueError as exc:
        raise RuntimeError(f"History {HISTORY_FILENAME} is not valid JSON, aborting.") from exc
    if not isinstance(loaded, dict):
        raise RuntimeError(f"History {HISTORY_FILENAME} is not an object, aborting.")
    history: History = {}
    for timestamp, entry in loaded.items():
        if not isinstance(entry, dict):
            raise RuntimeError(f"History {HISTORY_FILENAME} has an invalid entry {timestamp}, aborting.")
        count, uniques = entry.get("count"), entry.get("uniques")
        if not isinstance(count, int) or not isinstance(uniques, int):
            raise RuntimeError(f"History {HISTORY_FILENAME} has an invalid entry {timestamp}, aborting.")
        history[str(timestamp)] = {"count": count, "uniques": uniques}
    return history


def badge(label: str, value: int) -> InputFileContent:
    """Return a gist file in the shields.io endpoint schema."""
    return InputFileContent(
        json.dumps(
            {
                "schemaVersion": 1,
                "label": label,
                "message": str(value),
                "color": "blue",
                "namedLogo": "github",
                "logoColor": "white",
            }
        )
    )


def load_include_local() -> None:
    """Load the plain assignments from include.local.sh next to this script, the environment wins."""
    path = Path(__file__).parent / "include.local.sh"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, separator, value = line.strip().partition("=")
        if separator and key.isidentifier():
            os.environ.setdefault(key, value.strip().strip("\"'"))


def main() -> None:
    """Merge the clone traffic of the last 14 days into the gist and refresh both badges."""
    load_include_local()
    repo_token = os.environ["REPO_TOKEN"]
    gist_token = os.environ["GIST_TOKEN"]
    # initial_setup_github.sh rewrites this default, keep the call on one line.
    gist_id = os.environ.get("GIST_ID", "bbd0b99fa6259c0a5941b4df89398838")
    if not gist_id:
        raise SystemExit("GIST_ID is not set, run initial_setup_github.sh first.")
    repo_name = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)

    print(f"Fetching data for repo: {repo_name}")
    traffic = Github(auth=Auth.Token(repo_token)).get_repo(repo_name).get_clones_traffic()
    gist = Github(auth=Auth.Token(gist_token)).get_gist(gist_id)

    history: History = {}
    if HISTORY_FILENAME in gist.files:
        history = parse_history(gist.files[HISTORY_FILENAME].content)
        print(f"Loaded existing history ({len(history)} entries).")
    else:
        print("No history found, starting fresh.")

    for day in traffic.clones if traffic else []:
        history[str(day.timestamp)] = {"count": day.count, "uniques": day.uniques}
    total_clones = sum(day["count"] for day in history.values())
    print(f"New total clone count: {total_clones}")

    files: dict[str, InputFileContent | None] = {
        HISTORY_FILENAME: InputFileContent(json.dumps(history, indent=2)),
        CLONES_BADGE_FILENAME: badge("Clones", total_clones),
    }

    # A partial sum would look like a drop, so one failed image keeps the previous badge.
    owner = repo_name.partition("/")[0]
    downloads = [count for image in IMAGES if (count := fetch_ghcr_downloads(owner, image)) is not None]
    if len(downloads) == len(IMAGES):
        print(f"GHCR total downloads: {sum(downloads)}")
        files[GHCR_BADGE_FILENAME] = badge("ghcr.io pulls", sum(downloads))
    else:
        print("Skipping the GHCR badge update (keeping the previous value).")

    gist.edit(files=files)
    print("Gist updated.")


if __name__ == "__main__":
    main()
