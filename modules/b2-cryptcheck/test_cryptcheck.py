"""Offline checks using synthetic B2 failures and rclone's shared check engine."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import cryptcheck

BUSY = (
    "error computing hash: failed to open object to read nonce: "
    "failed to GET for download: Too busy. Please see documentation "
    "to learn when to retry. (503 too_busy)"
)
POPEN = subprocess.Popen


def response(*busy, code=1, extra=(), **reports):
    """Simulate only the rclone results that need a failing B2 remote."""

    def invoke(cmd, **kwargs):
        reports.setdefault("error", busy)
        for flag in ("error", "differ", "missing-on-dst", "missing-on-src", "match"):
            if "--" + flag in cmd:
                path = Path(cmd[cmd.index("--" + flag) + 1])
                path.write_text("".join(p + "\n" for p in reports.get(flag, ())))
        logs = [{"level": "error", "msg": BUSY, "object": p} for p in busy]
        stream = io.StringIO("".join(json.dumps(r) + "\n" for r in [*logs, *extra]))
        return nullcontext(SimpleNamespace(stderr=stream, returncode=code))

    return invoke


def local_check(cmd, **kwargs):
    # check and cryptcheck use the same reporting, filters and matcher.
    return POPEN(["rclone", "check", "--config", "/dev/null", *cmd[2:]], **kwargs)


class CryptcheckTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src, self.dst = root / "src", root / "dst"
        self.src.mkdir()
        self.dst.mkdir()
        self.sleep = self.enterContext(patch("cryptcheck.time.sleep"))
        self.requested: list[set[str]] = []

    def verify(self, *passes):
        steps = iter(passes)

        def invoke(cmd, **kwargs):
            self.assertEqual(cmd[:2], ["rclone", "cryptcheck"])
            self.assertIn("--one-way", cmd)
            self.assertIn("--use-json-log", cmd)
            if "--files-from-raw" in cmd:
                self.assertIn("--no-traverse", cmd)
                self.assertNotIn("--min-age", cmd)
                self.assertNotIn("--exclude", cmd)
                paths = Path(cmd[cmd.index("--files-from-raw") + 1])
                self.requested.append(set(paths.read_text().splitlines()))
            else:
                self.assertIn("--min-age", cmd)
                self.assertIn("--exclude", cmd)
                self.assertNotIn("--match", cmd)
            return next(steps)(cmd, **kwargs)

        with patch("cryptcheck.subprocess.Popen", side_effect=invoke):
            cryptcheck.verify(
                str(self.src),
                str(self.dst),
                ["--min-age", "48h", "--exclude", "*.tmp", "--log-level", "INFO"],
            )

    def test_clean_first_pass_respects_filters_and_one_way(self):
        (self.src / "recent").write_text("new")
        for path in (
            self.src / "same",
            self.dst / "same",
            self.dst / "remote-only",
            self.src / "skip.tmp",
        ):
            path.write_text("old")
            os.utime(path, (1, 1))
        self.verify(local_check)
        self.sleep.assert_not_called()

    def test_only_unresolved_paths_are_retried_verbatim(self):
        names = {"#literal", ";literal", " leading and trailing ", "nested/ü[1]"}
        for root in (self.src, self.dst):
            (root / "nested").mkdir()
            for name in names:
                (root / name).write_text("ok")
        (self.src / "unrelated").write_text("must not be checked")
        self.verify(
            response("already recovered", *names),
            response(*names, code=5, match=["already recovered"]),
            local_check,
        )
        self.assertEqual(self.requested, [names | {"already recovered"}, names])
        self.assertEqual(self.sleep.call_args_list, [call(60), call(300)])

    def test_persistent_503_is_bounded(self):
        with self.assertRaisesRegex(cryptcheck.CheckFailed, "still failing"):
            self.verify(response("a"), response("a"), response("a"))
        self.assertEqual(self.sleep.call_count, 2)

    def test_differences_or_missing_files_block_retry_even_with_503(self):
        for kind in ("differ", "missing-on-dst", "missing-on-src"):
            with self.subTest(kind=kind), self.assertRaises(cryptcheck.CheckFailed):
                self.verify(response("busy", **{kind: ["other"]}))
        self.sleep.assert_not_called()

    def test_other_failures_are_not_cleared_by_a_503(self):
        for failure in (
            response(),
            response("busy", code=7),
            response("busy", error=["unexpected"]),
            response("busy", extra=[{"level": "error", "msg": "failed to list directory"}]),
            response("busy", extra=[{"level": "error", "object": "x", "msg": "permission denied"}]),
            response(
                "busy", extra=[{"level": "notice", "msg": "Failed to cryptcheck: listing failed"}]
            ),
            response(
                "busy", extra=[{"level": "error", "object": "x", "msg": "other (503 too_busy)"}]
            ),
            response("one\ntwo"),
            response("../outside"),
        ):
            with self.assertRaises(cryptcheck.CheckFailed):
                self.verify(failure)
        self.sleep.assert_not_called()

    def test_successful_exit_without_a_verified_match_fails(self):
        for retry in (
            local_check,  # absent source, skipped silently by --one-way
            response(code=0, match=["different"]),
            response(
                code=0,
                match=["a"],
                extra=[{"level": "notice", "msg": "1 hashes could not be checked"}],
            ),
        ):
            with self.assertRaises(cryptcheck.CheckFailed):
                self.verify(response("a"), retry)

    def test_mismatch_discovered_on_retry_fails(self):
        (self.src / "a").write_text("abc")
        (self.dst / "a").write_text("xyz")
        with self.assertRaises(cryptcheck.CheckFailed):
            self.verify(response("a"), local_check)
        self.sleep.assert_called_once_with(60)

    def test_missing_destination_on_retry_fails(self):
        (self.src / "a").write_text("abc")
        with self.assertRaises(cryptcheck.CheckFailed):
            self.verify(response("a"), local_check)
        self.sleep.assert_called_once_with(60)
