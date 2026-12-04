"""Unit tests for tools/quarantine_check.py.

Stdlib only (unittest). Run from repo root:
    python3 -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))

import quarantine_check  # noqa: E402

TODAY = "2026-12-04"
FUTURE = "2026-12-18"   # 14 days after TODAY
EXPIRED = "2026-11-20"

VALID = """\
entries:
  - test_id: e2e::upload_download_roundtrip
    owner: "@jacobrenn"
    expires: 2026-12-18
    issue: "#21"
    reason: "intermittent 503 from storage stub"
    created: 2026-12-04
"""


def run_checker(text, today=TODAY, extra_args=()):
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as fh:
        fh.write(text)
        path = fh.name
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = quarantine_check.main([path, "--today", today, *extra_args])
        return code, buf.getvalue()
    finally:
        os.unlink(path)


class QuarantineCheckTests(unittest.TestCase):
    def test_empty_registry_passes(self):
        code, out = run_checker("entries: []\n")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out)

    def test_empty_file_passes_as_empty_registry(self):
        code, out = run_checker("")
        self.assertEqual(code, 0, out)

    def test_valid_entry_passes_and_annotates(self):
        code, out = run_checker(VALID)
        self.assertEqual(code, 0, out)
        self.assertIn("::notice title=Quarantined test::e2e::upload_download_roundtrip", out)
        self.assertIn("PASS", out)

    def test_valid_unquoted_values_pass(self):
        code, out = run_checker(VALID.replace('"#21"', "issue-21"))
        self.assertEqual(code, 0, out)

    def test_unquoted_hash_becomes_comment(self):
        # YAML treats "#21" after a space as a comment, leaving issue empty -> must fail.
        code, out = run_checker(VALID.replace('"#21"', "#21"))
        self.assertEqual(code, 1)
        self.assertIn("issue must be a non-empty string", out)

    def test_missing_owner_fails(self):
        bad = VALID.replace('    owner: "@jacobrenn"\n', "")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("missing required field(s): owner", out)
        self.assertIn("::error::", out)

    def test_placeholder_owner_fails(self):
        bad = VALID.replace('"@jacobrenn"', '"unknown"')
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("placeholder", out)

    def test_bot_owner_fails(self):
        bad = VALID.replace('"@jacobrenn"', '"@dependabot[bot]"')
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("human owner", out)

    def test_missing_expiry_fails(self):
        bad = VALID.replace("    expires: 2026-12-18\n", "")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("expires", out)

    def test_malformed_expiry_fails(self):
        bad = VALID.replace("expires: 2026-12-18", "expires: 18/12/2026")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("ISO date", out)

    def test_nonexistent_calendar_date_fails(self):
        bad = VALID.replace("expires: 2026-12-18", "expires: 2026-02-31")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("not a real calendar date", out)

    def test_expired_entry_fails_and_reblocks(self):
        bad = VALID.replace("expires: 2026-12-18", "expires: 2026-11-20").replace(
            "created: 2026-12-04", "created: 2026-11-10")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("expired on 2026-11-20", out)

    def test_expiry_before_created_fails(self):
        bad = VALID.replace("created: 2026-12-04", "created: 2026-12-30")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("before created", out)

    def test_quarantine_span_over_30d_hard_cap_fails(self):
        bad = VALID.replace("expires: 2026-12-18", "expires: 2027-02-15")  # 73d
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("hard cap", out)

    def test_duplicate_test_id_fails(self):
        bad = VALID + VALID  # same test_id twice
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("duplicate test_id", out)

    def test_unknown_field_fails(self):
        bad = VALID.replace("    reason:", "    expires_in: 30\n    reason:")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("unknown field(s): expires_in", out)

    def test_unknown_top_level_key_fails(self):
        bad = "quarantine: []\n" + VALID
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("unknown top-level key", out)

    def test_expiring_soon_warns_but_passes(self):
        soon = VALID.replace("expires: 2026-12-18", "expires: 2026-12-08")  # 4d left
        code, out = run_checker(soon)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::", out)

    def test_json_format_is_machine_readable(self):
        code, out = run_checker(VALID, extra_args=["--format", "json"])
        self.assertEqual(code, 0, out)
        import json
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["entries"][0]["test_id"], "e2e::upload_download_roundtrip")
        self.assertEqual(payload["entries"][0]["days_left"], 14)

    def test_tracked_registry_is_valid(self):
        path = os.path.join(REPO_ROOT, ".ci", "quarantine.yml")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = quarantine_check.main([path, "--today", TODAY])
        self.assertEqual(code, 0, buf.getvalue())

    def test_missing_registry_file_fails(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = quarantine_check.main(["/nonexistent/quarantine.yml", "--today", TODAY])
        self.assertEqual(code, 1)
        self.assertIn("registry not found", buf.getvalue())

    def test_bad_test_id_fails(self):
        bad = VALID.replace("e2e::upload_download_roundtrip", "not-a-valid-id")
        code, out = run_checker(bad)
        self.assertEqual(code, 1)
        self.assertIn("test_id", out)


if __name__ == "__main__":
    unittest.main()
