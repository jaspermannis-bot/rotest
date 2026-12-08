"""Active Tester role-award rules. The role is granted exactly once."""

from __future__ import annotations

from dataclasses import dataclass


class RoleError(ValueError):
    """Invalid completion or role-award state."""


DEFAULT_THRESHOLD = 5


@dataclass(frozen=True)
class CompletionState:
    total_completed: int
    already_awarded: bool
    awarded_now: bool


def should_award_active_tester(
    total_completed: int,
    already_awarded: bool,
    threshold: int = DEFAULT_THRESHOLD,
) -> bool:
    """Award only when the user first reaches ``threshold`` verified completions."""
    if already_awarded:
        return False
    if isinstance(total_completed, bool) or not isinstance(total_completed, int):
        raise RoleError("Completion count must be an integer")
    if total_completed < threshold:
        return False
    return True


def apply_completion(
    *,
    total_completed: int,
    already_completed_this_test: bool,
    already_awarded: bool,
    threshold: int = DEFAULT_THRESHOLD,
) -> CompletionState:
    """Apply one verified completion. Joining an unfinished test does not count."""
    if already_completed_this_test:
        raise RoleError("This user has already been marked complete for this test")
    if isinstance(total_completed, bool) or not isinstance(total_completed, int):
        raise RoleError("Completion count must be an integer")
    if total_completed < 0:
        raise RoleError("Completion count cannot be negative")
    new_total = total_completed + 1
    awarded_now = should_award_active_tester(new_total, already_awarded, threshold)
    return CompletionState(
        total_completed=new_total,
        already_awarded=already_awarded or awarded_now,
        awarded_now=awarded_now,
    )
