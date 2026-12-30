"""Verify one share, retrying only B2 nonce reads that returned 503 too_busy."""

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NONCE_READ = (
    "error computing hash: failed to open object to read nonce: failed to GET for download: "
)
TOO_BUSY = "(503 too_busy)"
DIFFERENCES = ("differ", "missing-on-dst", "missing-on-src")


class CheckFailed(Exception):
    pass


def run_check(command: list[str]) -> set[str]:
    """Stream progress to the journal and identify the cause of each file error."""
    busy = set()
    failed = False
    with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as proc:
        assert proc.stderr is not None
        for line in proc.stderr:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                print(line, file=sys.stderr, end="")
                failed = True
                continue
            level = entry["level"]
            msg = entry["msg"]
            path = entry.get("object", "")
            label = f"{path!r}: " if path else ""
            print(f"{level.upper()}: {label}{msg}", file=sys.stderr)
            if (
                level == "error"
                and msg.startswith(NONCE_READ)
                and msg.endswith(TOO_BUSY)
                # --error is a list of relative paths, one per line.
                and not any(c in path for c in "\r\n\0")
                and not {"", ".", ".."}.intersection(path.split("/"))
            ):
                busy.add(path)
            elif level not in ("info", "notice", "debug"):
                failed = True
            # A command-wide failure may appear only in the final notice.
            if msg.startswith("Failed to cryptcheck") and not msg.endswith(TOO_BUSY):
                failed = True
            # rclone includes files with no usable hash in --match.
            if "--match" in command and msg.endswith(" hashes could not be checked"):
                failed = True

    # A 503 can be wrapped as a generic error (1) or a temporary error (5).
    expected = (1, 5) if busy else (0,)
    if failed or proc.returncode not in expected:
        raise CheckFailed(f"cryptcheck failed (exit {proc.returncode}), no safe retry")
    return busy


def report(path: Path) -> set[str]:
    with path.open(encoding="utf-8", newline="\n") as lines:
        return {line.removesuffix("\n") for line in lines}


def verify(src: str, dst: str, filters: list[str]) -> None:
    base = ["rclone", "cryptcheck", src, dst, "--one-way", "--use-json-log"]
    with tempfile.TemporaryDirectory() as tmp:
        pending: set[str] = set()
        for attempt, delay in enumerate((0, 60, 300)):
            work = Path(tmp) / str(attempt)
            work.mkdir()
            errors = work / "errors"
            command = [*base, "--error", str(errors)]
            for kind in DIFFERENCES:
                command += ["--" + kind, str(work / kind)]
            if attempt == 0:
                command += filters
            else:
                print(f"Retry {attempt}: {len(pending)} B2 nonce read(s) in {delay}s", flush=True)
                time.sleep(delay)
                # Only files selected by the original filters can be here.
                # rclone rejects --min-age/--exclude alongside --files-from-raw.
                previous = Path(tmp) / str(attempt - 1) / "errors"
                command += [
                    "--files-from-raw",
                    str(previous),
                    "--no-traverse",
                    "--match",
                    str(work / "match"),
                    "--log-level",
                    "INFO",
                ]

            busy = run_check(command)
            if any((work / kind).stat().st_size for kind in DIFFERENCES):
                raise CheckFailed("missing or different files")
            if report(errors) != busy:
                raise CheckFailed("error report does not match B2 nonce failures")
            if attempt:
                # --one-way can silently skip a source that has disappeared.
                matched = report(work / "match")
                if matched & busy or (matched | busy) != pending:
                    raise CheckFailed("retry did not account for every requested file")
            if not busy:
                return
            pending = busy
        raise CheckFailed(f"{len(pending)} B2 nonce read(s) still failing after two retries")


if __name__ == "__main__":
    try:
        verify(sys.argv[1], sys.argv[2], sys.argv[3:])
    except (CheckFailed, OSError) as exc:
        sys.exit(f"ERROR: {exc}")
