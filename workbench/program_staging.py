"""Ephemeral display counters. Only the verified staging commit can publish results."""
from dataclasses import replace
import re
import time

from sciauto.fs_atomic import atomic_write_bytes
from workbench import execution_policy, provenance
from workbench.identity import is_reparse_or_link
from workbench.program_records import _sci_counts


def _marker(control, program):
    return control / f"progress-{program.identity}.live"


def _read_marker(control, path):
    from workbench import agent_tools

    if not path.is_file():
        return None
    if any(is_reparse_or_link(p) for p in (control.parent.parent, control.parent, control, path)):
        return None
    data, _ = agent_tools._read_regular_file_nofollow(path, 256)
    match = re.fullmatch(rb"(sciauto-(?:py|r)-[0-9a-f]{16}) ([0-9]{1,20}) ([1-9][0-9]{0,9})"
                         rb" (manual|batches) ([0-9]{1,10}|-) ([0-9]{1,10}|-)", data)
    if not match or not execution_policy.staged_registration(control, match[1].decode()).is_file():
        return None
    return match


def read_live(program):
    control = provenance.workspace_vault_path(program.root) / "execution"
    path = _marker(control, program)
    try:
        match = _read_marker(control, path)
        if not match or not 0 <= time.time() - path.stat().st_mtime <= 6:
            return None
        sequence, mode = int(match[3]), match[4].decode()
        done, total = None, None
        if mode == "batches" or (match[5], match[6]) != (b"-", b"-"):
            done, total = int(match[5]), int(match[6])
            _sci_counts(mode, sequence, done, total)
        return dict(sequence=sequence, mode=mode, completed=done, total=total, updatedAt=int(match[2])/1e9)
    except (OSError, ValueError):
        return None


class StageProgress:
    """Sample the immutable, completed slot while the normal process guard polls."""

    def __init__(self, program, control, cname, guard):
        self.program = program
        self.path = _marker(control, program)
        self.cname = cname
        self.guard = guard
        self.next_check = 0
        self.last = 0
        self.refresh_at = 0

    def attach(self, directory):
        self.program = replace(self.program, root=directory)
        (directory / self.program.relative).parent.mkdir(exist_ok=True)

    def __call__(self):
        self.guard()
        now = time.monotonic()
        if now < self.next_check:
            return
        self.next_check = now + .4
        try:
            record = self.program.snapshot(polling=True)
            if record and (record["sequence"] > self.last or now >= self.refresh_at):
                self._publish(record, now)
        except (OSError, ValueError):
            # Visibility never substitutes for final verification or interrupts a run.
            return

    def _publish(self, record, now):
        fields = [self.cname, int(1e9 * record["updatedAt"]), record["sequence"],
                  record["mode"], record["completed"], record["total"]]
        data = " ".join("-" if f is None else str(f) for f in fields)
        atomic_write_bytes(self.path, data.encode())
        self.last = record["sequence"]
        self.refresh_at = now + 2

    def close(self):
        if self.last:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass  # Registration removal and expiry also invalidate the marker.
