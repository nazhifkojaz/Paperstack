"""Unit tests for the handle rules."""

import re

import pytest

from app.core.username import (
    MAX_LENGTH,
    MIN_LENGTH,
    RESERVED_USERNAMES,
    generate_placeholder_username,
    normalize_username,
    validate_username,
)


class TestNormalize:
    def test_trims_and_lowercases(self) -> None:
        assert normalize_username("  AliceSmith \n") == "alicesmith"

    def test_none_and_empty_become_empty(self) -> None:
        assert normalize_username(None) == ""
        assert normalize_username("   ") == ""


class TestValidate:
    @pytest.mark.parametrize(
        "name", ["abc", "alice", "a-b_c", "user2026", "a1", "x" * MAX_LENGTH]
    )
    def test_accepts_valid(self, name: str) -> None:
        if len(name) < MIN_LENGTH:
            pytest.skip("covered by the length test")
        ok, reason = validate_username(name)
        assert ok, f"{name!r} rejected: {reason}"
        assert reason is None

    def test_uppercase_is_normalised_not_rejected(self) -> None:
        ok, _ = validate_username("AliceSmith")
        assert ok

    @pytest.mark.parametrize("name", ["", "a", "ab"])
    def test_rejects_too_short(self, name: str) -> None:
        ok, reason = validate_username(name)
        assert not ok
        assert "at least" in reason

    def test_rejects_too_long(self) -> None:
        ok, reason = validate_username("x" * (MAX_LENGTH + 1))
        assert not ok
        assert "at most" in reason

    @pytest.mark.parametrize(
        "name",
        [
            "-alice",  # leading separator
            "alice-",  # trailing separator
            "_alice",
            "alice_",
            "ali ce",  # space
            "ali.ce",  # dot
            "ali@ce",
            "ali/ce",
            "aliceé",
        ],
    )
    def test_rejects_bad_shape(self, name: str) -> None:
        ok, reason = validate_username(name)
        assert not ok
        assert reason

    @pytest.mark.parametrize("name", sorted(RESERVED_USERNAMES))
    def test_rejects_every_reserved_name(self, name: str) -> None:
        ok, reason = validate_username(name)
        assert not ok, f"{name!r} should be rejected"
        # A reserved name shorter than the minimum is refused on length first,
        # and that is fine — it is still refused. `me` is the only such entry;
        # it stays in the list so the intent survives if MIN_LENGTH ever drops.
        expected = "reserved" if len(name) >= MIN_LENGTH else "at least"
        assert expected in reason

    def test_reserved_check_is_case_insensitive(self) -> None:
        ok, _ = validate_username("ADMIN")
        assert not ok


class TestMigrationParity:
    """The validator and the backfill must agree, or the migration can assign
    a handle the app would refuse."""

    def test_reserved_list_matches_the_migration(self) -> None:
        source = (
            __import__("pathlib")
            .Path("alembic/versions/7c1a4b9e2d05_signup_profile_fields.py")
            .read_text()
        )
        block = source.split("RESERVED = (", 1)[1].split(")", 1)[0]
        in_migration = set(re.findall(r'"([a-z0-9_-]+)"', block))
        assert in_migration == set(RESERVED_USERNAMES)

    def test_every_reserved_name_would_also_fail_validation(self) -> None:
        for name in RESERVED_USERNAMES:
            ok, _ = validate_username(name)
            assert not ok


class TestPlaceholder:
    """A brand-new account is minted a handle, because `username` is NOT NULL.

    An insert that omits it fails against the real schema, so the generator
    has to produce something the validator would also accept — otherwise the
    account exists but its own handle is unusable on the setup screen.
    """

    def test_placeholder_passes_validation(self) -> None:
        ok, reason = validate_username(generate_placeholder_username())
        assert ok, reason

    def test_placeholder_is_already_canonical(self) -> None:
        name = generate_placeholder_username()
        assert normalize_username(name) == name

    def test_placeholders_do_not_repeat(self) -> None:
        assert len({generate_placeholder_username() for _ in range(1000)}) == 1000

    def test_shape_matches_the_migration_fallback(self) -> None:
        """The migration hands undeducible rows `'user-' || left(hex, 12)`.

        Same shape here, so "assigned rather than chosen" stays one rule for
        the client to recognise on the setup screen.
        """
        assert re.fullmatch(r"user-[0-9a-f]{12}", generate_placeholder_username())
