"""Belnap four-valued tables: design component 10 (join and meet tables), Req 11.10, 11.13, 11.14."""
from __future__ import annotations

import itertools

import pytest

from capme.epistemic import belnap
from capme.epistemic.belnap import JOIN, MEET, Belnap

N, T, F, B = Belnap.N, Belnap.T, Belnap.F, Belnap.B
VALUES = (N, T, F, B)

# Written out from the design tables; rows are the left operand, columns the right operand.
JOIN_TABLE = {
    N: {N: N, T: T, F: F, B: B},
    T: {N: T, T: T, F: B, B: B},
    F: {N: F, T: B, F: F, B: B},
    B: {N: B, T: B, F: B, B: B},
}
MEET_TABLE = {
    N: {N: N, T: N, F: N, B: N},
    T: {N: N, T: T, F: N, B: T},
    F: {N: N, T: N, F: F, B: F},
    B: {N: N, T: T, F: F, B: B},
}


def test_enum_members_and_values():
    assert [m.name for m in Belnap] == ["T", "F", "N", "B"]
    assert Belnap.T.value == "T"
    assert Belnap.F.value == "F"
    assert Belnap.N.value == "N"
    assert Belnap.B.value == "B"


def test_enum_is_a_str():
    assert Belnap.T == "T"
    assert isinstance(Belnap.B, str)


def test_enum_from_value():
    assert Belnap("T") is T
    assert Belnap("B") is B
    with pytest.raises(ValueError):
        Belnap("X")


def test_exports():
    assert set(belnap.__all__) == {"JOIN", "MEET", "Belnap", "claim_value", "dominant", "node_value"}


def test_tables_are_total():
    assert len(JOIN) == 16
    assert len(MEET) == 16
    assert set(JOIN) == set(itertools.product(VALUES, VALUES))
    assert set(MEET) == set(itertools.product(VALUES, VALUES))


@pytest.mark.parametrize(("a", "b"), list(itertools.product(VALUES, VALUES)))
def test_join_entry(a: Belnap, b: Belnap):
    assert JOIN[a, b] is JOIN_TABLE[a][b]


@pytest.mark.parametrize(("a", "b"), list(itertools.product(VALUES, VALUES)))
def test_meet_entry(a: Belnap, b: Belnap):
    assert MEET[a, b] is MEET_TABLE[a][b]


def test_join_values_are_belnap_members():
    assert all(isinstance(v, Belnap) for v in JOIN.values())
    assert all(isinstance(v, Belnap) for v in MEET.values())


def test_tables_are_read_only():
    with pytest.raises(TypeError):
        JOIN[N, N] = B  # type: ignore[index]
    with pytest.raises(TypeError):
        MEET[N, N] = B  # type: ignore[index]


# --- laws, checked over the whole four-value domain -----------------------------------

@pytest.mark.parametrize(("a", "b"), list(itertools.product(VALUES, VALUES)))
def test_join_commutative(a: Belnap, b: Belnap):
    assert JOIN[a, b] is JOIN[b, a]


@pytest.mark.parametrize(("a", "b"), list(itertools.product(VALUES, VALUES)))
def test_meet_commutative(a: Belnap, b: Belnap):
    assert MEET[a, b] is MEET[b, a]


@pytest.mark.parametrize(("a", "b", "c"), list(itertools.product(VALUES, VALUES, VALUES)))
def test_join_associative(a: Belnap, b: Belnap, c: Belnap):
    assert JOIN[JOIN[a, b], c] is JOIN[a, JOIN[b, c]]


@pytest.mark.parametrize(("a", "b", "c"), list(itertools.product(VALUES, VALUES, VALUES)))
def test_meet_associative(a: Belnap, b: Belnap, c: Belnap):
    assert MEET[MEET[a, b], c] is MEET[a, MEET[b, c]]


@pytest.mark.parametrize("a", VALUES)
def test_join_idempotent(a: Belnap):
    assert JOIN[a, a] is a


@pytest.mark.parametrize("a", VALUES)
def test_meet_idempotent(a: Belnap):
    assert MEET[a, a] is a


@pytest.mark.parametrize("a", VALUES)
def test_n_is_join_identity(a: Belnap):
    assert JOIN[N, a] is a
    assert JOIN[a, N] is a


@pytest.mark.parametrize("a", VALUES)
def test_b_absorbs_in_join(a: Belnap):
    """Req 11.13: x ⊕ ⊤ = ⊤."""
    assert JOIN[a, B] is B
    assert JOIN[B, a] is B


@pytest.mark.parametrize("a", VALUES)
def test_n_absorbs_in_meet(a: Belnap):
    assert MEET[N, a] is N
    assert MEET[a, N] is N


@pytest.mark.parametrize("a", VALUES)
def test_b_is_meet_identity(a: Belnap):
    assert MEET[B, a] is a
    assert MEET[a, B] is a


@pytest.mark.parametrize(("a", "b"), list(itertools.product(VALUES, VALUES)))
def test_absorption_laws(a: Belnap, b: Belnap):
    assert JOIN[a, MEET[a, b]] is a
    assert MEET[a, JOIN[a, b]] is a


def test_t_and_f_are_incomparable():
    assert JOIN[T, F] is B
    assert MEET[T, F] is N


def test_join_of_t_and_n_stays_t():
    # Req 11.15: no conflict arises from T and bottom.
    assert JOIN[T, N] is T
    assert JOIN[N, N] is N
    assert JOIN[T, T] is T


def test_join_produces_b_only_from_b_or_t_with_f():
    producing_b = {(a, b) for (a, b), v in JOIN.items() if v is B}
    assert producing_b == {(T, F), (F, T), (B, N), (B, T), (B, F), (B, B), (N, B), (T, B), (F, B)}


@pytest.mark.parametrize("a", [N, T])
@pytest.mark.parametrize("b", [N, T])
def test_join_without_b_or_f_never_gives_b(a: Belnap, b: Belnap):
    assert JOIN[a, b] is not B
