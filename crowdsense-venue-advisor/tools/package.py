#!/usr/bin/env python3
"""Deterministic marketplace ZIP packager & validator for CrowdSense Venue Advisor.

Uses Python standard library only. Produces byte-for-byte reproducible ZIP archives:
- Fixed ZipInfo timestamp (2020-01-01 00:00:00)
- Fixed Unix file permissions (0644)
- Sorted archive entries
- Includes only required buyer-facing text files (`SKILL.md` at archive root)
- Excludes `src/`, `tools/`, `tests/`, `.gitignore`, `__pycache__/`, `*.pyc`
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import zipfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ZIP_PATH = SKILL_ROOT.parent / "crowdsense-venue-advisor.zip"
INCLUDED_TOP_LEVEL = ("SKILL.md", "scripts", "references", "assets")
ALLOWED_EXTENSIONS = {".md", ".py", ".json", ".txt"}
FORBIDDEN_PARTS = {"src", "tools", "tests", "__pycache__", ".venv", "venv", "node_modules"}
FIXED_DATE_TIME = (2020, 1, 1, 0, 0, 0)


def _parse_frontmatter(skill_md: str) -> dict[str, str]:
    match = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", skill_md, flags=re.S)
    if not match:
        raise RuntimeError("SKILL.md is missing valid YAML frontmatter.")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        m = re.match(r"^([a-zA-Z0-9_-]+):\s*(.+?)\s*$", line)
        if m:
            fields[m.group(1)] = m.group(2).strip('"').strip("'")
    return fields


def collect_files(root: Path = SKILL_ROOT) -> list[Path]:
    files: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if rel.parts[0] not in INCLUDED_TOP_LEVEL:
            continue
        if any(part in FORBIDDEN_PARTS for part in rel.parts):
            continue
        if p.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise RuntimeError(f"Non-text or disallowed file in package scope: {rel.as_posix()}")
        files.append(p)
    return sorted(files, key=lambda item: item.relative_to(root).as_posix())


def build_zip(output_path: Path = DEFAULT_ZIP_PATH, root: Path = SKILL_ROOT) -> list[str]:
    files = collect_files(root)
    arcnames: list[str] = []
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in files:
            arcname = file_path.relative_to(root).as_posix()
            # Normalize CRLF -> LF so ZIP hashes match across Windows & Linux CI.
            data = file_path.read_bytes().replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            zf.writestr(info, data)
            arcnames.append(arcname)
    return arcnames


def validate_zip(zip_path: Path = DEFAULT_ZIP_PATH) -> dict[str, object]:
    if not zip_path.exists():
        raise RuntimeError(f"ZIP not found: {zip_path}")
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        if "SKILL.md" not in names:
            raise RuntimeError("ZIP is missing SKILL.md at archive root.")
        for name in names:
            parts = Path(name).parts
            if any(part in FORBIDDEN_PARTS for part in parts):
                raise RuntimeError(f"Forbidden directory included in ZIP: {name}")
            if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
                raise RuntimeError(f"Disallowed file extension in ZIP: {name}")
        skill_text = zf.read("SKILL.md").decode("utf-8")
        fm = _parse_frontmatter(skill_text)
        if not fm.get("name") or not fm.get("description"):
            raise RuntimeError("SKILL.md frontmatter must contain non-empty 'name' and 'description'.")
        # Ensure every script referenced as scripts/<name>.py in SKILL.md exists in the ZIP.
        referenced = set(re.findall(r"scripts/[a-zA-Z0-9_]+\.py", skill_text))
        missing = sorted(r for r in referenced if r not in names)
        if missing:
            raise RuntimeError(f"SKILL.md references scripts missing from ZIP: {missing}")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    return {
        "zip_path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "sha256": digest,
        "file_count": len(names),
        "files": names,
        "skill_name": fm["name"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build & validate reproducible Agensi marketplace ZIP.")
    parser.add_argument("--output", type=Path, default=DEFAULT_ZIP_PATH, help="Output ZIP path.")
    parser.add_argument("--validate-only", action="store_true", help="Validate existing ZIP without rebuilding.")
    args = parser.parse_args(argv)

    if not args.validate_only:
        build_zip(args.output)
    summary = validate_zip(args.output)
    print(f"ZIP OK: {summary['zip_path']} ({summary['size_bytes']} B, {summary['file_count']} files)")
    print(f"SHA256: {summary['sha256']}")
    for name in summary["files"]:
        print(f"  - {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
