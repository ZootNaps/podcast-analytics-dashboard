"""Toolchain smoke test: proves the pytest harness itself runs.

Real tests (parsers, matcher, registry sync) arrive with T1.3+.
"""

from pullers._not_implemented import exit_not_implemented


def test_pytest_harness_runs():
    assert 1 + 1 == 2


def test_not_implemented_helper_exits_with_failure():
    import pytest

    with pytest.raises(SystemExit) as excinfo:
        exit_not_implemented("npm run example", "a later task")
    assert excinfo.value.code == 1
