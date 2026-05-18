"""Manage confirmed and pending semantic problem clusters."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIRMED_PATH = PROJECT_ROOT / "confirmed_clusters.json"
DEFAULT_PENDING_PATH = PROJECT_ROOT / "pending_review.json"


def _read_json(path: Path) -> dict:
    if not path.exists() or path.stat().st_size == 0:
        return {}
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_confirmed_clusters(path: str | Path = DEFAULT_CONFIRMED_PATH) -> list[dict]:
    """Read confirmed clusters. Missing or empty files return an empty list."""
    data = _read_json(Path(path))
    clusters = data.get("clusters", [])
    if not isinstance(clusters, list):
        return []
    return [c for c in clusters if isinstance(c, dict) and c.get("confirmed", True)]


def save_pending_clusters(
    pending: list[dict],
    path: str | Path = DEFAULT_PENDING_PATH,
) -> None:
    """Append newly created clusters to the pending review file."""
    if not pending:
        return

    path = Path(path)
    data = _read_json(path)
    existing = data.get("pending_clusters", [])
    if not isinstance(existing, list):
        existing = []

    seen = {str(c.get("name") or c.get("cluster_name") or "") for c in existing if isinstance(c, dict)}
    for item in pending:
        name = str(item.get("cluster_name") or item.get("name") or "").strip()
        if not name or name in seen:
            continue
        existing.append({
            "name": name,
            "description": item.get("root_cause", ""),
            "example_keywords": item.get("sample_keywords", []) or item.get("included_keywords", [])[:5],
            "root_cause": item.get("root_cause", ""),
            "product_action": item.get("product_action", ""),
            "evidence_samples": item.get("evidence_samples", [])[:3],
            "confirmed": False,
            "created_at": date.today().isoformat(),
        })
        seen.add(name)

    data["version"] = data.get("version", "1.0")
    data["last_updated"] = date.today().isoformat()
    data["pending_clusters"] = existing
    _write_json(path, data)


def confirm_clusters(
    names: list[str] | None = None,
    confirmed_path: str | Path = DEFAULT_CONFIRMED_PATH,
    pending_path: str | Path = DEFAULT_PENDING_PATH,
    confirm_all: bool = False,
) -> None:
    """Move selected pending cluster names into confirmed_clusters.json."""
    confirmed_path = Path(confirmed_path)
    pending_path = Path(pending_path)
    confirmed_data = _read_json(confirmed_path) or {"version": "1.0", "clusters": []}
    pending_data = _read_json(pending_path)

    confirmed = confirmed_data.get("clusters", [])
    if not isinstance(confirmed, list):
        confirmed = []
    pending = pending_data.get("pending_clusters", [])
    if not isinstance(pending, list):
        pending = []

    requested = set(names or [])
    confirmed_names = {str(c.get("name", "")) for c in confirmed if isinstance(c, dict)}
    remaining = []
    moved_count = 0

    for item in pending:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("cluster_name") or "").strip()
        should_confirm = confirm_all or name in requested
        if should_confirm and name and name not in confirmed_names:
            confirmed.append({
                "name": name,
                "description": item.get("description") or item.get("root_cause", ""),
                "example_keywords": item.get("example_keywords", []) or item.get("sample_keywords", []),
                "confirmed": True,
            })
            confirmed_names.add(name)
            moved_count += 1
        elif not should_confirm:
            remaining.append(item)

    if moved_count == 0:
        return

    confirmed_data["version"] = confirmed_data.get("version", "1.0")
    confirmed_data["last_updated"] = date.today().isoformat()
    confirmed_data["clusters"] = confirmed
    pending_data["pending_clusters"] = remaining
    pending_data["last_updated"] = date.today().isoformat()

    _write_json(confirmed_path, confirmed_data)
    if remaining or pending_path.exists():
        _write_json(pending_path, pending_data)


def get_cluster_names_for_prompt(confirmed_clusters: list[dict]) -> str:
    """Format confirmed cluster names for the merge prompt."""
    lines = []
    for c in confirmed_clusters:
        name = str(c.get("name", "")).strip()
        if not name:
            continue
        desc = str(c.get("description", "")).strip()
        lines.append(f"- {name}：{desc}" if desc else f"- {name}")
    return "\n".join(lines)


def get_keyword_reference_for_prompt(
    confirmed_clusters: list[dict],
    max_keywords: int = 50,
) -> str:
    """Collect example keywords from confirmed clusters for extraction prompts."""
    keywords: list[str] = []
    seen: set[str] = set()
    for c in confirmed_clusters:
        for kw in c.get("example_keywords", []) or []:
            kw = str(kw).strip()
            if kw and kw not in seen:
                keywords.append(kw)
                seen.add(kw)
            if len(keywords) >= max_keywords:
                return " / ".join(keywords)
    return " / ".join(keywords)


def main() -> None:
    parser = argparse.ArgumentParser(description="Confirm pending semantic clusters.")
    sub = parser.add_subparsers(dest="command", required=True)
    confirm = sub.add_parser("confirm", help="move pending clusters into confirmed library")
    confirm.add_argument("--all", action="store_true", help="confirm all pending clusters")
    confirm.add_argument("--names", nargs="*", default=[], help="cluster names to confirm")
    args = parser.parse_args()

    if args.command == "confirm":
        confirm_clusters(args.names, confirm_all=args.all)
        print("confirmed_clusters.json 已更新")


if __name__ == "__main__":
    main()
