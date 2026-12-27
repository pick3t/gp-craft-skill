"""Inspect all index blobs and tracked working files. Private exclusion terms stay external."""

import argparse
import ipaddress
import re
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = {".py", ".md", ".cjs", ".txt", ".yaml", ".json"}
PATTERNS = {
    "personal path": r"(?i)(?:/(?:home|users)/[^/\s]+|(?:/(?:mnt)/[a-z]/|[a-z]:[\\/])users[\\/])",
    "email": r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b",
    "credential": r"(?i)(?:-----BEGIN [\w ]*PRIVATE KEY|(?:gh[pousr]_|github_pat_|sk-)[\w-]{20,}|AKIA[A-Z0-9]{16}|(?:password|api[_-]?key|secret|token)\s*[:=]\s*[\"'][\w/+.-]{12,})",
    "embedded resource": r"data:[\w/.-]+;base64,[A-Za-z0-9+/]{80,}|version https://git-lfs[.]github[.]com/spec/",
}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def normalized(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def inspect(path, data, terms):
    if (
        path.suffix not in TEXT
        and path.as_posix() not in ("LICENSE", ".gitignore", "scripts/audio_to_gp8/review.html")
    ) or b"\0" in data:
        return {"binary or unapproved type"}
    try:
        text = path.as_posix() + "\n" + data.decode("utf-8")
    except UnicodeDecodeError:
        return {"non-UTF8 content"}
    if path.as_posix() == "LICENSE":
        text = re.sub(r"(?m)^Copyright \(c\) \d{4} [^\n]+$", "", text)
    issues = {label for label, pattern in PATTERNS.items() if re.search(pattern, text)}
    flat = normalized(text)
    if any(term in flat for term in terms):
        issues.add("excluded name")
    for m in re.finditer(r"(?<![.\d])(?:\d{1,3}\.){3}\d{1,3}(?![.\d])", text):
        try:
            address = ipaddress.ip_address(m.group())
        except ValueError:
            continue
        if address.is_private or address.is_link_local:
            issues.add("non-public IP")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--exclude-file", type=Path, required=True, help="private UTF-8 names, one per line"
    )
    args = parser.parse_args()
    terms = set(
        filter(None, map(normalized, args.exclude_file.read_text(encoding="utf-8").splitlines()))
    )
    if not terms:
        parser.error("empty exclusion list")
    errors = []
    entries = git("ls-files", "--stage", "-z").rstrip(b"\0").split(b"\0")
    for entry in entries:
        meta, raw = entry.split(b"\t", 1)
        mode, oid, stage = meta.decode().split()
        path = Path(raw.decode())
        local = ROOT / path
        if stage != "0" or not mode.startswith("100") or local.is_symlink() or not local.is_file():
            errors.append((str(path), "missing, unmerged or nonregular"))
            continue
        blob = git("cat-file", "blob", oid)
        for data in {blob, local.read_bytes()}:
            errors.extend((str(path), reason) for reason in inspect(path, data, terms))
    if git("diff", "--cached", "HEAD", "--", "LICENSE") or git("diff", "--", "LICENSE"):
        errors.append(("LICENSE", "modified license"))
    print(
        f"{len(entries)} index entries and working copies, {len(terms)} exclusions, {len(errors)} findings"
    )
    for name, reason in errors:
        print(name, reason)
    raise SystemExit(bool(errors))


if __name__ == "__main__":
    main()
