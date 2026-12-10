"""``queue.yaml`` and the budget planner (ADR-0022 item 5, owner corrections 5 and 6, D1511).

The controller creates an instance only when ``balance - estimated block cost`` stays at or above
the floor of EUR 3.00. Vast reports the balance in USD, so the floor is converted with
``usd_per_eur``, a deliberately high rate (never below 1.0) that makes the USD floor larger, never
smaller. Only approved blocks are runnable; block 3 needs the owner's approval after blocks 1-2
(correction 5). ``python -m vast.budget [--balance-usd X --price-usd-h Y]`` prints the plan.
"""

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

QUEUE_FILE = Path(__file__).resolve().parent / "queue.yaml"
OWNER_FLOOR_EUR = 3.00
OWNER_IDLE_MIN = 10


class BudgetError(ValueError):
    """A malformed queue, or a create that would cross the floor."""


@dataclass(frozen=True)
class Budget:
    """Floor, conversion rate, model pull size and idle minutes per block."""

    floor_eur: float
    usd_per_eur: float
    pull_gb: float
    idle_min: int


@dataclass(frozen=True)
class Step:
    """One planned job of a block."""

    name: str
    minutes: int
    note: str = ""


@dataclass(frozen=True)
class Block:
    """One instance's worth of work; ``pull_gb`` overrides the budget default (e.g. a bake-off)."""

    block_id: int
    name: str
    approved: bool
    steps: tuple[Step, ...]
    pull_gb: float | None = None

    @property
    def minutes(self) -> int:
        """Total planned minutes, create and idle included."""
        return sum(s.minutes for s in self.steps)


@dataclass(frozen=True)
class Queue:
    """The parsed ``queue.yaml``."""

    budget: Budget
    blocks: tuple[Block, ...]

    def block(self, block_id: int) -> Block:
        """The block with ``block_id``; raises ``KeyError`` when absent."""
        for blk in self.blocks:
            if blk.block_id == block_id:
                return blk
        raise KeyError(block_id)

    def pull_gb(self, block: Block) -> float:
        """GB the block's instance pulls (the block's own figure, else the default)."""
        return block.pull_gb if block.pull_gb is not None else self.budget.pull_gb

    def runnable(self, done: frozenset[int]) -> list[Block]:
        """Approved blocks not yet done, in order."""
        return [b for b in self.blocks if b.approved and b.block_id not in done]


def _exact(raw: object, keys: set[str], optional: set[str], where: str) -> Mapping[str, Any]:
    if not isinstance(raw, dict) or not keys <= set(raw) <= keys | optional:
        msg = f"{where}: expected keys {sorted(keys)} (+ {sorted(optional)})"
        raise BudgetError(msg)
    return raw


def _budget(raw: object) -> Budget:
    b = _exact(raw, {"floor_eur", "usd_per_eur", "pull_gb", "idle_min"}, set(), "budget")
    budget = Budget(
        float(b["floor_eur"]), float(b["usd_per_eur"]), float(b["pull_gb"]), int(b["idle_min"])
    )
    if budget.floor_eur < OWNER_FLOOR_EUR or budget.idle_min < OWNER_IDLE_MIN:
        msg = f"budget: floor >= EUR {OWNER_FLOOR_EUR} and idle_min >= {OWNER_IDLE_MIN} (owner)"
        raise BudgetError(msg)
    if budget.usd_per_eur < 1.0 or budget.pull_gb <= 0:
        msg = "budget: usd_per_eur must be >= 1.0 and pull_gb > 0"
        raise BudgetError(msg)
    return budget


def _block(raw: object) -> Block:
    b = _exact(raw, {"id", "name", "approved", "steps"}, {"pull_gb"}, "block")
    steps = []
    for raw_step in b["steps"] or []:
        s = _exact(raw_step, {"name", "min"}, {"note"}, f"block {b['id']} step")
        steps.append(Step(str(s["name"]), int(s["min"]), str(s.get("note", ""))))
    if not steps or not isinstance(b["approved"], bool):
        msg = f"block {b['id']}: needs steps and a boolean approved"
        raise BudgetError(msg)
    pull = float(b["pull_gb"]) if "pull_gb" in b else None
    return Block(int(b["id"]), str(b["name"]), b["approved"], tuple(steps), pull)


def load_queue(path: Path = QUEUE_FILE) -> Queue:
    """Parse and check ``queue.yaml``.

    Raises:
        BudgetError: on any shape or owner-rule violation.
    """
    raw = _exact(
        yaml.safe_load(path.read_text(encoding="utf-8")), {"budget", "blocks"}, set(), "queue"
    )
    blocks = tuple(_block(b) for b in raw["blocks"] or [])
    if len({b.block_id for b in blocks}) != len(blocks):
        msg = "queue: duplicate block id"
        raise BudgetError(msg)
    return Queue(_budget(raw["budget"]), blocks)


def check_floor(*, balance_usd: float, cost_usd: float, budget: Budget) -> float:
    """EUR left after the block; raises :class:`BudgetError` below the floor.

    >>> b = Budget(floor_eur=3.0, usd_per_eur=1.2, pull_gb=27, idle_min=10)
    >>> round(check_floor(balance_usd=12.0, cost_usd=3.6, budget=b), 2)
    7.0
    """
    left_eur = (balance_usd - cost_usd) / budget.usd_per_eur
    if left_eur < budget.floor_eur:
        msg = f"below the floor: EUR {left_eur:.2f} left < EUR {budget.floor_eur:.2f}"
        raise BudgetError(msg)
    return left_eur


def plan_table(queue: Queue, *, balance_usd: float, price_usd_h: float) -> str:
    """A Markdown table: minutes, USD cost and EUR balance after each runnable block in turn."""
    rows = ["| block | name | min | cost USD | EUR after | status |", "|---|---|---|---|---|---|"]
    left = balance_usd
    for blk in queue.blocks:
        cost = price_usd_h * blk.minutes / 60
        if not blk.approved:
            status = "not approved (owner)"
        else:
            left -= cost
            ok = left / queue.budget.usd_per_eur >= queue.budget.floor_eur
            status = "ok" if ok else "BELOW FLOOR"
        after = f"{left / queue.budget.usd_per_eur:.2f}" if blk.approved else "-"
        rows.append(
            f"| {blk.block_id} | {blk.name} | {blk.minutes} | {cost:.2f} | {after} | {status} |"
        )
    return "\n".join(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """Print the plan table for a given balance and hourly price."""
    parser = argparse.ArgumentParser(prog="vast.budget")
    parser.add_argument("--balance-usd", type=float, required=True)
    parser.add_argument("--price-usd-h", type=float, required=True)
    args = parser.parse_args(argv)
    sys.stdout.write(
        plan_table(load_queue(), balance_usd=args.balance_usd, price_usd_h=args.price_usd_h) + "\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
