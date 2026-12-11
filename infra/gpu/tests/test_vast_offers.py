"""Offer search and ranking (ADR-0022 item 5, owner plan section 4)."""

from typing import Any

import pytest
from vast.offers import EU_COUNTRIES, Offer, offer_query, rank_offers


def _raw(**kw: Any) -> dict[str, Any]:
    base = {
        "id": 101,
        "machine_id": 7,
        "dph_total": 0.51,
        "inet_down_cost": 0.0,
        "num_gpus": 2,
        "gpu_name": "RTX 3090",
        "geolocation": "Ireland, IE",
        "inet_down": 1500.0,
        "inet_up": 800.0,
        "reliability2": 0.99,
    }
    return base | kw


def test_the_query_holds_every_owner_filter() -> None:
    q = offer_query(disk_gb=100)
    assert q["num_gpus"] == {"eq": 2}
    assert q["gpu_name"] == {"eq": "RTX 3090"}
    assert q["inet_down"] == {"gte": 1000}
    assert q["inet_up"] == {"gte": 500}
    assert q["reliability2"] == {"gte": 0.95}
    assert q["rentable"] == {"eq": True}
    assert q["geolocation"] == {"in": list(EU_COUNTRIES)}
    assert q["disk_space"] == {"gte": 100}
    assert q["type"] == "on-demand"
    assert {"IE", "DE", "FR", "NL", "PL"} <= set(EU_COUNTRIES)
    assert not {"US", "GB", "CH", "NO"} & set(EU_COUNTRIES)


def test_cheapest_block_cost_wins_including_the_pull() -> None:
    cheap_rate_dear_pull = _raw(id=1, machine_id=1, dph_total=0.40, inet_down_cost=0.04)
    dearer_rate_free_pull = _raw(id=2, machine_id=2, dph_total=0.45, inet_down_cost=0.0)
    ranked = rank_offers([cheap_rate_dear_pull, dearer_rate_free_pull], minutes=160, pull_gb=27)
    # 0.40*160/60 + 27*0.04 = 2.15 > 0.45*160/60 = 1.20
    assert [o.offer_id for o in ranked] == [2, 1]
    assert ranked[0].block_cost_usd(160, 27) == pytest.approx(1.20)


@pytest.mark.parametrize(
    "bad",
    [
        {"num_gpus": 1},
        {"gpu_name": "RTX 4090"},
        {"inet_down": 999.0},
        {"inet_up": 499.0},
        {"reliability2": 0.94},
        {"geolocation": "Texas, US"},
        {"geolocation": None},
        {"dph_total": None},
    ],
)
def test_offers_breaking_a_filter_are_dropped_even_if_the_api_returns_them(
    bad: dict[str, Any],
) -> None:
    assert rank_offers([_raw(**bad)], minutes=60, pull_gb=27) == []


def test_blacklisted_machines_are_skipped() -> None:
    offers = [_raw(id=1, machine_id=7), _raw(id=2, machine_id=8, dph_total=0.9)]
    ranked = rank_offers(offers, minutes=60, pull_gb=27, blacklist=frozenset({7}))
    assert [o.offer_id for o in ranked] == [2]


def test_an_offer_keeps_no_address() -> None:
    offer = Offer.from_api(_raw(public_ipaddr="192.0.2.1", hostname="h.example"))
    assert offer is not None
    assert "192.0.2.1" not in repr(offer)
    assert offer.country == "IE"
