import pytest

from rotest.roles import (
    RoleError,
    apply_completion,
    should_award_active_tester,
)


def test_award_exactly_once_at_five():
    assert should_award_active_tester(4, False) is False
    assert should_award_active_tester(5, False) is True
    assert should_award_active_tester(6, False) is True
    assert should_award_active_tester(5, True) is False
    assert should_award_active_tester(100, True) is False


def test_joining_unfinished_does_not_award():
    # Role logic only runs against verified completion counts, not joins.
    assert should_award_active_tester(0, False) is False
    state = apply_completion(
        total_completed=4,
        already_completed_this_test=False,
        already_awarded=False,
    )
    assert state.total_completed == 5
    assert state.awarded_now is True
    assert state.already_awarded is True

    later = apply_completion(
        total_completed=5,
        already_completed_this_test=False,
        already_awarded=True,
    )
    assert later.awarded_now is False
    assert later.already_awarded is True
    assert later.total_completed == 6


def test_duplicate_completion_rejected():
    with pytest.raises(RoleError, match="already been marked complete"):
        apply_completion(
            total_completed=3,
            already_completed_this_test=True,
            already_awarded=False,
        )


def test_custom_threshold():
    assert should_award_active_tester(2, False, threshold=3) is False
    state = apply_completion(
        total_completed=2,
        already_completed_this_test=False,
        already_awarded=False,
        threshold=3,
    )
    assert state.awarded_now is True
