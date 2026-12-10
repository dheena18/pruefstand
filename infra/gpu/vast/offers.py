"""Vast offer search and ranking (ADR-0022 item 5; owner plan section 4).

Filters (owner): 2x RTX 3090, an EU country, ``inet_down >= 1000``, ``inet_up >= 500``,
``reliability >= 0.95``, rentable, on-demand, enough disk. Ranked by the cost of the block:
``dph_total * minutes / 60 + pull_gb * inet_down_cost`` (the advertised price excludes bandwidth).
The filters are applied again on the reply, so a lax API never rents a wrong host. An
:class:`Offer` keeps only what ranking needs: never an address or hostname.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

EU_COUNTRIES = (
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
)  # fmt: skip
GPU_NAME = "RTX 3090"
NUM_GPUS = 2
MIN_INET_DOWN = 1000.0
MIN_INET_UP = 500.0
MIN_RELIABILITY = 0.95


def offer_query(disk_gb: int) -> dict[str, Any]:
    """The search body for ``POST /bundles/``, cheapest first."""
    return {
        "num_gpus": {"eq": NUM_GPUS},
        "gpu_name": {"eq": GPU_NAME},
        "geolocation": {"in": list(EU_COUNTRIES)},
        "inet_down": {"gte": int(MIN_INET_DOWN)},
        "inet_up": {"gte": int(MIN_INET_UP)},
        "reliability2": {"gte": MIN_RELIABILITY},
        "rentable": {"eq": True},
        "disk_space": {"gte": disk_gb},
        "type": "on-demand",
        "order": [["dph_total", "asc"]],
    }


def _num(raw: Mapping[str, Any], key: str) -> float | None:
    value = raw.get(key)
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


@dataclass(frozen=True)
class Offer:
    """One rentable offer, reduced to the ranking fields."""

    offer_id: int
    machine_id: int
    dph_total: float
    inet_down_cost: float
    country: str

    @classmethod
    def from_api(cls, raw: Mapping[str, Any]) -> "Offer | None":
        """An offer that passes every owner filter, else ``None``."""
        nums = {k: _num(raw, k) for k in ("dph_total", "inet_down", "inet_up", "reliability2")}
        geo = raw.get("geolocation")
        country = geo.rsplit(",", 1)[-1].strip() if isinstance(geo, str) else ""
        ok = (
            None not in nums.values()
            and raw.get("num_gpus") == NUM_GPUS
            and raw.get("gpu_name") == GPU_NAME
            and country in EU_COUNTRIES
            and (nums["inet_down"] or 0) >= MIN_INET_DOWN
            and (nums["inet_up"] or 0) >= MIN_INET_UP
            and (nums["reliability2"] or 0) >= MIN_RELIABILITY
            and isinstance(raw.get("id"), int)
            and isinstance(raw.get("machine_id"), int)
        )
        if not ok:
            return None
        return cls(
            offer_id=int(raw["id"]),
            machine_id=int(raw["machine_id"]),
            dph_total=float(nums["dph_total"] or 0),
            inet_down_cost=_num(raw, "inet_down_cost") or 0.0,
            country=country,
        )

    def block_cost_usd(self, minutes: float, pull_gb: float) -> float:
        """Rent for ``minutes`` plus the model pull at the host's download price."""
        return self.dph_total * minutes / 60 + pull_gb * self.inet_down_cost


def rank_offers(
    raw_offers: Iterable[Mapping[str, Any]],
    *,
    minutes: float,
    pull_gb: float,
    blacklist: frozenset[int] = frozenset(),
) -> list[Offer]:
    """Valid, non-blacklisted offers, cheapest block first (ties: lower offer id)."""
    offers = [o for o in map(Offer.from_api, raw_offers) if o is not None]
    offers = [o for o in offers if o.machine_id not in blacklist]
    return sorted(offers, key=lambda o: (o.block_cost_usd(minutes, pull_gb), o.offer_id))
