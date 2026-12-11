import pytest

from app.core.modules import check_compatibility, registry
from app.core.versioning import compat_problems, parse_version, satisfies


def test_semver():
    assert parse_version("1.10.0") > parse_version("1.9.9")
    with pytest.raises(ValueError):
        parse_version("1.0")


@pytest.mark.parametrize("version,spec,ok", [
    ("1.2.0", ">=1.1.0", True), ("1.0.9", ">=1.1.0", False),
    ("1.5.0", ">=1.2.0,<2.0.0", True), ("2.0.0", ">=1.2.0,<2.0.0", False), ("1.0.0", "==1.0.0", True),
])
def test_constraints(version, spec, ok):
    assert satisfies(version, spec) is ok


def test_incompatible_set_is_detected():
    mods = {"security": {"version": "1.0.0", "requires": {}},
            "api": {"version": "1.1.0", "requires": {"security": ">=1.1.0", "billing": ">=1.0.0"}}}
    assert compat_problems(mods) == ["api requires security >=1.1.0, found 1.0.0",
                                     "api requires missing module 'billing'"]


def test_current_modules_are_compatible():
    reg = registry()
    assert {"agents", "security", "retrieval", "ingestion", "api"} <= set(reg)
    assert check_compatibility() == []
