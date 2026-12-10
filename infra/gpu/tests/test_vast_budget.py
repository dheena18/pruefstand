"""queue.yaml and the budget planner (ADR-0022 item 5, owner corrections 5/6, D1511)."""

from pathlib import Path

import pytest
from vast.budget import (
    BudgetError,
    Queue,
    check_floor,
    load_queue,
    plan_table,
)

QUEUE = Path(__file__).resolve().parents[1] / "vast" / "queue.yaml"


@pytest.fixture(scope="module")
def queue() -> Queue:
    return load_queue(QUEUE)


def test_floor_and_idle_follow_the_owner(queue: Queue) -> None:
    assert queue.budget.floor_eur == 3.00
    assert queue.budget.idle_min == 10  # correction 5: 10, not 5
    assert queue.budget.usd_per_eur >= 1.0  # never lowers the USD floor


def test_block_1_includes_t47b_because_no_v1_dataset_exists(queue: Queue) -> None:
    block = queue.block(1)
    names = [s.name for s in block.steps]
    assert "t4.7b-review-closed-book" in names
    assert block.minutes == 165  # 160 of the plan + 5 for the 10-min idle rule
    assert block.approved


def test_block_2_has_no_275_and_block_3_needs_approval(queue: Queue) -> None:
    text = " ".join(s.name + " " + s.note for s in queue.block(2).steps)
    assert "#275" not in text
    assert "#267" in text
    assert "#274" in text
    assert queue.block(2).approved
    assert not queue.block(3).approved


def test_the_floor_is_checked_in_eur_after_the_estimate(queue: Queue) -> None:
    b = queue.budget
    # balance 10 USD = 8.33 EUR at 1.20; cost 6 USD = 5.00 EUR -> 3.33 EUR left: ok
    assert check_floor(balance_usd=10.0, cost_usd=6.0, budget=b) == pytest.approx(10 / 1.2 - 5)
    with pytest.raises(BudgetError, match="floor"):
        check_floor(balance_usd=10.0, cost_usd=6.5, budget=b)


def test_an_unapproved_block_never_plans_as_runnable(queue: Queue) -> None:
    assert [blk.block_id for blk in queue.runnable(done=frozenset())] == [1, 2]
    assert [blk.block_id for blk in queue.runnable(done=frozenset({1}))] == [2]


def test_the_plan_table_shows_minutes_cost_and_balance_after(queue: Queue) -> None:
    table = plan_table(queue, balance_usd=20.0, price_usd_h=0.51)
    lines = table.splitlines()
    assert lines[0].startswith("| block")
    row1 = next(line for line in lines if line.startswith("| 1 "))
    assert "165" in row1
    assert "1.40" in row1  # 0.51 * 165 / 60 = 1.4025 USD
    assert any("not approved" in line for line in lines if line.startswith("| 3 "))


@pytest.mark.parametrize(
    "bad",
    [
        "budget: {floor_eur: 2.0, usd_per_eur: 1.2, pull_gb: 27, idle_min: 10}\nblocks: []\n",
        "budget: {floor_eur: 3.0, usd_per_eur: 1.2, pull_gb: 27, idle_min: 5}\nblocks: []\n",
        "budget: {floor_eur: 3.0, usd_per_eur: 0.9, pull_gb: 27, idle_min: 10}\nblocks: []\n",
        "budget: {floor_eur: 3.0, usd_per_eur: 1.2, pull_gb: 27, idle_min: 10, x: 1}\nblocks: []\n",
        "budget: {floor_eur: 3.0, usd_per_eur: 1.2, pull_gb: 27, idle_min: 10}\n"
        "blocks: [{id: 1, name: a, approved: true, steps: []}]\n",
    ],
)
def test_a_bad_queue_refuses_to_load(tmp_path: Path, bad: str) -> None:
    path = tmp_path / "queue.yaml"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(BudgetError):
        load_queue(path)
