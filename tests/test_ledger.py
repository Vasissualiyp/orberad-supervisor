"""The counting behind the caps."""

from __future__ import annotations

import threading

import pytest
from agentctl_core.kernel.errors import RateLimited

from actl_supervisor import ledger
from conftest import NOW


def test_count_in_an_hour(rt):
    for age in (10, 20, 3599, 3601, 9000):
        ledger.add("replies", NOW - age, ref="box1/a", since="s")
    assert ledger.count("replies", NOW) == 3
    assert ledger.count("escalations", NOW) == 0


def test_admit_says_when(rt):
    ledger.add("replies", NOW - 3000, ref="r", since="1")
    ledger.add("replies", NOW - 100, ref="r", since="2")
    ledger.admit("replies", 3, NOW)
    with pytest.raises(RateLimited) as found:
        ledger.admit("replies", 2, NOW)
    assert found.value.retry_after == 600
    with pytest.raises(RateLimited):
        ledger.admit("replies", 0, NOW)


def test_old_and_many_go(rt):
    ledger.add("replies", NOW - 8 * 86400, ref="r", since="old")
    ledger.add("replies", NOW, ref="r", since="new")
    assert [e["since"] for e in ledger.entries("replies")] == ["new"]
    rt.store("ledger").update(
        lambda d: {"replies": [{"at": NOW, "id": str(n)} for n in range(900)]}
    )
    ledger.add("replies", NOW, ref="r", since="x")
    assert len(ledger.entries("replies")) == ledger.MOST


def test_once_a_turn_and_taken_back(rt):
    entry = ledger.add("replies", NOW, ref="box1/a", since="s1")
    assert ledger.done("replies", "box1/a", "s1")
    assert not ledger.done("replies", "box1/a", "s2")
    assert not ledger.done("replies", "box1/b", "s1")
    ledger.remove("replies", entry["id"])
    assert not ledger.done("replies", "box1/a", "s1")


def test_what_is_not_a_number_is_not_counted(rt):
    rows = [{"at": v} for v in ("soon", True, float("inf"), float("nan"), -1, 1e300)]
    rows += [7, {}, {"at": NOW}]
    rt.store("ledger").update(lambda d: {"replies": rows, "starts": "no"})
    assert ledger.count("replies", NOW) == 1 and ledger.count("starts", NOW) == 0


def test_two_at_once_cannot_pass_the_cap(rt):
    passed, refused = [], []
    gate = threading.Barrier(8)

    def one():
        gate.wait()
        try:
            with ledger.lock():
                ledger.admit("replies", 3, NOW)
                ledger.add("replies", NOW, ref="r", since="s")
            passed.append(1)
        except RateLimited:
            refused.append(1)

    threads = [threading.Thread(target=one) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (len(passed), len(refused)) == (3, 5)


def test_the_newest_escalations_first(rt):
    for n in range(12):
        ledger.add("escalations", NOW + n, ref=f"box1/a{n}", since="s", name="n", text="t")
    found = ledger.recent_escalations()
    assert len(found) == 10 and found[0]["ref"] == "box1/a11" and found[0]["id"].startswith("e-")
