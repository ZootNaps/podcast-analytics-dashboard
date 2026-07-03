"""Shared helper for not-yet-implemented CLI entry points.

Every npm script defined by the solution design must exist from day one.
Until its real module lands (T1.2+), it exits loudly with a plain-language
message instead of a confusing 'module not found' traceback.
"""

import sys


def exit_not_implemented(command: str, planned_task: str) -> None:
    """Print a clear 'not built yet' message and exit with failure status."""
    sys.stderr.write(
        f"'{command}' is not implemented yet.\n"
        f"This command is planned for {planned_task} of spec 001 "
        f"(see .start/specs/001-podcast-analytics-dashboard/plan/phase-1.md).\n"
        f"Nothing is wrong with your setup — the feature just hasn't been built.\n"
    )
    sys.exit(1)
