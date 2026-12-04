#!/usr/bin/env python3
"""Audit the flake quarantine registry (.ci/quarantine.yml).

Dependency-free: Python >= 3.8 standard library only. The registry uses a
deliberately restricted YAML subset (a single top-level `entries:` list of
flat `key: value` mappings), which this script parses directly.

Emits GitHub Actions annotations (::notice / ::warning / ::error) plus a
human-readable report, and exits non-zero when the registry is invalid or any
quarantine entry is expired (expired quarantine re-blocks the pipeline).

Usage:
  python3 tools/quarantine_check.py [path] [--format text|json] [--today YYYY-MM-DD]

`--today` exists for deterministic testing.
"""
import argparse
import json
import re
import sys
from datetime import date

ALLOWED_KEYS = {"test_id", "owner", "expires", "issue", "reason", "created", "created_by"}
REQUIRED_KEYS = {"test_id", "owner", "expires", "issue", "reason", "created"}
MAX_QUARANTINE_DAYS = 30
WARNING_WINDOW_DAYS = 7
TEST_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+::[A-Za-z0-9_.\-/\[\] ]+$")
OWNER_RE = re.compile(r"^@?[A-Za-z0-9][A-Za-z0-9-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PLACEHOLDER_OWNERS = {"unknown", "todo", "tbd", "n/a", "none", "nobody", "everyone", "owner", "team"}


def _strip_inline_comment(text):
    out, quote, i = [], None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#" and (i == 0 or text[i - 1] in " \t"):
            break
        out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def parse_registry(path):
    """Parse the restricted YAML subset. Returns (entries_list, errors_list)."""
    errors = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return None, ["registry not found: {}".format(path)]
    except OSError as exc:
        return None, ["cannot read registry {}: {}".format(path, exc)]

    entries = []
    current = None
    in_entries = False
    seen_top_keys = set()

    for lineno, raw in enumerate(lines, 1):
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        stripped = raw.rstrip("\n")
        indent = len(stripped) - len(stripped.lstrip(" "))
        if "\t" in stripped[:indent + 1]:
            errors.append("line {}: tab characters are not supported; use spaces".format(lineno))
            continue
        body = _strip_inline_comment(stripped.strip()).strip()
        if not body:
            continue

        if indent == 0:
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", body)
            if not m:
                errors.append("line {}: expected a top-level 'key: value' line, got {!r}".format(lineno, body))
                continue
            key, value = m.group(1), m.group(2).strip()
            seen_top_keys.add(key)
            if key != "entries":
                errors.append("line {}: unknown top-level key {!r} (only 'entries' is allowed)".format(lineno, key))
                in_entries = False
                continue
            in_entries = True
            if value in ("", "[]"):
                if value == "[]":
                    in_entries = False  # explicit empty list
                continue
            errors.append("line {}: 'entries:' must be a list (use 'entries:' on its own line or 'entries: []')".format(lineno))
            continue

        # indented content must belong to entries:
        if not in_entries:
            errors.append("line {}: content outside of 'entries:' list: {!r}".format(lineno, body))
            continue

        if body.startswith("- "):
            if current is not None:
                entries.append(current)
            current = {}
            body = body[2:].strip()
            if not body:
                continue
        elif body == "-":
            if current is not None:
                entries.append(current)
            current = {}
            continue
        else:
            if current is None:
                errors.append("line {}: key/value {!r} appears before any '- ' list item".format(lineno, body))
                continue

        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", body)
        if not m:
            errors.append("line {}: expected 'key: value', got {!r}".format(lineno, body))
            continue
        key, value = m.group(1), _unquote(m.group(2))
        if key in current:
            errors.append("line {}: duplicate key {!r} in entry".format(lineno, key))
        current[key] = value

    if current is not None:
        entries.append(current)
    if not in_entries and "entries" not in seen_top_keys and not entries:
        # completely empty file / only comments -> treat as empty registry
        return [], errors
    return entries, errors


def parse_date_field(entry, field, where, errors):
    raw = entry.get(field)
    if raw is None:
        return None
    if not isinstance(raw, str) or not ISO_DATE_RE.match(raw.strip()):
        errors.append("{}: {} must be an ISO date YYYY-MM-DD, got {!r}".format(where, field, raw))
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        errors.append("{}: {} is not a real calendar date: {!r}".format(where, field, raw))
        return None


def check_entry(idx, entry):
    errors, notices = [], []
    if not isinstance(entry, dict):
        return ["entry[{}]: must be a mapping, got {}".format(idx, type(entry).__name__)], notices, None, None

    test_id = entry.get("test_id")
    if isinstance(test_id, str):
        test_id = test_id.strip()
    where = "entry[{}] {}".format(idx, test_id or "<no test_id>")

    missing = sorted(REQUIRED_KEYS - set(entry))
    unknown = sorted(set(entry) - ALLOWED_KEYS)
    if missing:
        errors.append("{}: missing required field(s): {}".format(where, ", ".join(missing)))
    if unknown:
        errors.append("{}: unknown field(s): {}".format(where, ", ".join(unknown)))

    if test_id is not None:
        if not test_id or not TEST_ID_RE.match(test_id):
            errors.append("{}: test_id must look like '<suite>::<name>', got {!r}".format(where, test_id))

    owner = entry.get("owner")
    if owner is not None:
        o = owner.strip()
        bare = o.lstrip("@").lower()
        if not o:
            errors.append("{}: owner must be a non-empty string".format(where))
        elif bare in PLACEHOLDER_OWNERS:
            errors.append("{}: owner {!r} is a placeholder, not an accountable human".format(where, owner))
        elif o.lower().startswith("@bot") or o.lower().endswith("[bot]"):
            errors.append("{}: owner {!r} is a bot; quarantine requires a human owner".format(where, owner))
        elif not OWNER_RE.match(o):
            errors.append("{}: owner {!r} is not a valid GitHub handle or team slug (e.g. '@octocat' or '@org/team')".format(where, owner))

    created = parse_date_field(entry, "created", where, errors)
    expires = parse_date_field(entry, "expires", where, errors)
    if created and expires:
        if expires < created:
            errors.append("{}: expires ({}) is before created ({})".format(where, expires, created))
        elif (expires - created).days > MAX_QUARANTINE_DAYS:
            errors.append("{}: quarantine span of {}d exceeds the hard cap of {}d".format(
                where, (expires - created).days, MAX_QUARANTINE_DAYS))

    for field in ("issue", "reason"):
        value = entry.get(field)
        if field in entry and (not isinstance(value, str) or not value.strip()):
            errors.append("{}: {} must be a non-empty string".format(where, field))

    if test_id and expires:
        notices.append("{}: quarantined until {} (see issue {}) - non-blocking".format(
            test_id, expires, entry.get("issue", "?")))
    return errors, notices, test_id, expires


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("registry", nargs="?", default=".ci/quarantine.yml")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--today", default=None, help="YYYY-MM-DD; defaults to today (test hook)")
    args = ap.parse_args(argv)

    if args.today:
        try:
            today = date.fromisoformat(args.today)
        except ValueError:
            print("::error::--today must be YYYY-MM-DD, got {!r}".format(args.today))
            return 2
    else:
        today = date.today()

    entries, errors = parse_registry(args.registry)
    entries = entries or []
    report = {"registry": args.registry, "today": today.isoformat(), "entries": [], "errors": errors, "warnings": []}

    seen = {}
    for i, entry in enumerate(entries):
        e, notices, test_id, expires = check_entry(i, entry)
        errors.extend(e)
        for notice in notices:
            report.setdefault("notices", []).append(notice)
        if isinstance(test_id, str) and test_id:
            seen.setdefault(test_id, []).append(i)
        if test_id and expires:
            days_left = (expires - today).days
            if days_left < 0:
                errors.append("{}: quarantine expired on {} ({}d overdue); re-blocks the pipeline".format(
                    test_id, expires, -days_left))
            elif days_left <= WARNING_WINDOW_DAYS:
                report["warnings"].append("{}: quarantine expires in {}d ({}); owner must renew or fix".format(
                    test_id, days_left, expires))
            report["entries"].append({
                "test_id": test_id,
                "owner": entry.get("owner"),
                "expires": expires.isoformat(),
                "days_left": days_left,
            })

    for test_id, idxs in sorted(seen.items()):
        if len(idxs) > 1:
            errors.append("duplicate test_id {!r} in entries {}".format(test_id, idxs))

    report["ok"] = not errors
    report["errors"] = errors

    if args.format == "json":
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print("quarantine audit: {} (today={})".format(args.registry, today.isoformat()))
        for notice in report.get("notices", []):
            print("::notice title=Quarantined test::{}".format(notice))
        for warning in report["warnings"]:
            print("::warning::{}".format(warning))
        for error in errors:
            print("::error::{}".format(error))
        print("result: {} ({} quarantined, {} error(s), {} warning(s))".format(
            "FAIL" if errors else "PASS", len(report["entries"]), len(errors), len(report["warnings"])))

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
