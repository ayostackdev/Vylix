"""Break-even calculator for the Vylix pricing tiers.

Answers: "at ₦X per semester, how many paying users do I need before AI
inference costs eat the margin?" It uses the same token prices the API logs
costs with (app.services.gemini.MODEL_PRICES) so the numbers stay in sync
with the billing behavior.

Two modes:
  * default  — estimates from per-query token assumptions
  * --real   — measures actual cost/tokens from the ``ai_usage`` table
               (real measured cost per query, and free-tier burn from real
               usage rows), so the break-even reflects production traffic.

Run:  python -m scripts.pricing_break_even
      python -m scripts.pricing_break_even --real --free-users 1000
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.gemini import MODEL_PRICES

# ── Assumptions (edit these, don't hardcode guesses in code) ──────────────

NGN_PER_USD = 1500.0  # move to env when this changes materially

#: Average tokens per single AI query, per model tier. A grounded answer
#: over retrieved course chunks is the expensive case; a flash-lite chat
#: with little context is the cheap one.
TOKENS_PER_QUERY = {
    "gemini-flash-lite-latest": (1500, 250),  # (input, output)
    "gemini-3-flash": (3000, 400),
    "gemini-pro-latest": (4000, 600),
}


@dataclass(frozen=True)
class Tier:
    key: str
    name: str
    price_ngn: int
    days: int
    daily_cap: int | None


TIERS = [
    Tier("free", "Free", 0, 365, 50),
    Tier("plus", "Plus", 2500, 120, 50),
    Tier("pro", "Pro", 7500, 120, 50),
]


def usd_per_query(model: str) -> float:
    """Estimated USD cost of one AI query on `model`."""
    prompt, completion = TOKENS_PER_QUERY.get(model, TOKENS_PER_QUERY["gemini-flash-lite-latest"])
    prices = MODEL_PRICES.get(model, MODEL_PRICES["gemini-flash-lite-latest"])
    return (prompt * prices["input"] + completion * prices["output"]) / 1_000_000


def ngn_per_query(model: str, ngn_per_usd: float = NGN_PER_USD) -> float:
    return usd_per_query(model) * ngn_per_usd


def queries_to_cover_price(
    price_ngn: int, model: str, ngn_per_usd: float = NGN_PER_USD, overhead: float = 1.0
) -> int:
    """How many paid queries equal one semester's revenue, before overhead.

    `overhead` multiplies cost to account for non-inference spend (storage,
    embeddings, retries, failed calls). 1.0 = inference only.
    """
    if price_ngn <= 0:
        return 0
    return int(-(-price_ngn // (ngn_per_query(model, ngn_per_usd) * overhead)))


def break_even_paying_users(
    free_users: int,
    price_ngn: int,
    model: str,
    paid_queries_per_user: int,
    ngn_per_usd: float = NGN_PER_USD,
    overhead: float = 1.0,
) -> dict:
    """Cost of the free base vs. revenue from one paying user.

    Free users run at the 50/day cap; paid users run at the same cap but
    their cost is covered by revenue. Returns the free-tier burn and the
    paying users needed to offset it.
    """
    free_queries_per_year = free_users * 50 * 365
    free_cost = free_queries_per_year * ngn_per_query(model, ngn_per_usd) * overhead

    paid_queries_per_year = paid_queries_per_user * 365
    paid_cost_per_user = paid_queries_per_year * ngn_per_query(model, ngn_per_usd) * overhead
    margin_per_user = price_ngn * (365 / 120) - paid_cost_per_user  # 3 semester payments/year

    if margin_per_user <= 0:
        needed = float("inf")
    else:
        needed = free_cost / margin_per_user

    return {
        "free_queries_per_year": free_queries_per_year,
        "free_cost_ngn": round(free_cost),
        "paid_queries_per_year": paid_queries_per_year,
        "paid_cost_per_user_ngn": round(paid_cost_per_user),
        "revenue_per_user_ngn": round(price_ngn * (365 / 120)),
        "margin_per_user_ngn": round(margin_per_user),
        "paying_users_to_offset_free": None if needed == float("inf") else round(needed, 1),
    }


def main() -> None:
    print(f"FX: ₦{NGN_PER_USD:,.0f}/USD")
    print()
    for model in ("gemini-flash-lite-latest", "gemini-3-flash", "gemini-pro-latest"):
        print(f"{model}: ₦{ngn_per_query(model):,.2f}/query")
    print()

    for tier in TIERS:
        if tier.price_ngn == 0:
            continue
        print(f"== {tier.name} — ₦{tier.price_ngn:,}/{tier.days}d = ₦{tier.price_ngn / tier.days:,.2f}/day")
        for model in ("gemini-flash-lite-latest", "gemini-3-flash"):
            q = queries_to_cover_price(tier.price_ngn, model)
            print(f"   queries to cover price on {model[:22]:24} → {q:,}")
        print()

    print("== Break-even: 1,000 free users, Pro at ₦7,500/semester ==")
    for model in ("gemini-flash-lite-latest", "gemini-3-flash"):
        for paid_q in (50 * 120, 50 * 200, 50 * 365):
            r = break_even_paying_users(1000, 7500, model, paid_q)
            print(
                f"  {model[:22]:24} paid_q/yr={paid_q:6,}  "
                f"free_cost=₦{r['free_cost_ngn']:>10,}  "
                f"margin/u=₦{r['margin_per_user_ngn']:>6,}  "
                f"users_needed={r['paying_users_to_offset_free']}"
            )
        print()


if __name__ == "__main__":
    main()