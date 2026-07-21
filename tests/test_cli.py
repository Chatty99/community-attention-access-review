from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from community_access_review.cli import main


class CliTests(unittest.TestCase):
    def test_status_is_inactive_and_offline(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            exit_code = main(["status"])
        self.assertEqual(exit_code, 0)
        document = json.loads(output.getvalue())
        self.assertEqual(document["status"], "inactive_pending_written_approval")
        self.assertFalse(document["live_enabled_by_default"])
        self.assertEqual(
            document["allowed_subreddits"],
            [
                "investing",
                "stocks",
                "stocks_picks",
                "stockmarket",
                "theraceto10million",
                "theraceto1million",
                "wallstreetbets",
            ],
        )
        self.assertFalse(document["scheduler_included"])
        self.assertFalse(document["broker_integration_included"])

    def test_run_once_requires_separate_command_confirmation(self) -> None:
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
            main(
                [
                    "run-once",
                    "--database",
                    "synthetic.sqlite3",
                    "--symbols-file",
                    "synthetic-symbols.txt",
                ]
            )
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--confirm-approved-use", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
