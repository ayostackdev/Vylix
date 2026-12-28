"""Vylix pricing tiers — single source of truth.

Free forever, plus two paid tiers: Plus and Pro (Pro priced ~3x Plus).

Every tier (including the AI Top-Ups) is defined here so the quota resolver,
storage enforcement, payment activation and the public /plans endpoint all
agree on the same numbers.

Free tier: 50 AI queries/day for everyone, forever, no card, no expiry.
Plus:  ₦X  per semester (3 payments per academic year) — unlimited? no.
Pro:   3x Plus per semester.

Prices are in kobo (Monnify works in the minor unit of NGN).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

MB = 1024 * 1024

# Free tier daily AI query allowance (50 for everyone — the user's requested cap).
FREE_DAILY_LIMIT = 50
# Generous first-day allowance so new users see value before the wall tightens.
FIRST_DAY_BOOST_LIMIT = 100
FIRST_DAY_BOOST_DURATION = timedelta(hours=24)

# Free storage vault allowance (applies to every user, paid or not).
FREE_STORAGE_BYTES = 25 * MB

# Soft daily cap for long-duration plans to spread usage across the subscription.
PAID_DAILY_SOFT_CAP = 50


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    price_kobo: int
    duration_days: int | None
    query_quota: int | None  # None = no AI query entitlement (free tier uses the daily counter)
    storage_bytes: int  # additional vault allowance granted on top of the free base
    tagline: str
    featured: bool = False
    daily_query_cap: int | None = None  # soft per-day limit; None = uncapped within quota
    features: tuple[str, ...] = ()

    @property
    def price_ngn(self) -> int:
        return self.price_kobo // 100


# Semester = 120 days (a standard academic semester). Students are charged 3x
# per academic year: once per semester, so a full year is 3 payments.
STUDENT_SEMESTER_DAYS = 120

PLUS_PRICE_KOBO = 250000  # ₦2,500 per semester
PRO_PRICE_KOBO = 750000  # ₦7,500 per semester (3x Plus)

PLANS: dict[str, Plan] = {
    "free": Plan(
        key="free",
        name="Vylix Free",
        price_kobo=0,
        duration_days=None,
        query_quota=None,
        storage_bytes=0,
        tagline="50 AI queries a day, forever. Just sign in.",
        features=("50 AI queries/day", "Full course uploads & vault", "No card, no expiry"),
    ),
    "plus": Plan(
        key="plus",
        name="Vylix Plus",
        price_kobo=PLUS_PRICE_KOBO,
        duration_days=STUDENT_SEMESTER_DAYS,
        query_quota=None,  # uncapped; the 50/day soft cap keeps it fair
        storage_bytes=500 * MB,
        tagline="No daily query limits. Whole-semester access.",
        featured=True,
        daily_query_cap=PAID_DAILY_SOFT_CAP,
        features=("Unlimited AI queries (50/day soft cap)", "500MB extra vault storage", "Priority AI responses"),
    ),
    "pro": Plan(
        key="pro",
        name="Vylix Pro",
        price_kobo=PRO_PRICE_KOBO,
        duration_days=STUDENT_SEMESTER_DAYS,
        query_quota=None,
        # Pro = 12GB vault. Storage is not local disk: vault bytes live in
        # R2/Supabase, so the Contabo VPS only needs RAM headroom for the
        # API + worker (see DevOps.txt). 12GB is the ceiling for Pro.
        storage_bytes=12000 * MB,
        tagline="3x the price of Plus, with the whole toolset.",
        daily_query_cap=PAID_DAILY_SOFT_CAP,
        features=(
            "Unlimited AI queries (50/day soft cap)",
            "12GB extra vault storage",
            "Priority AI responses",
            "Advanced study agent & practice quizzes",
        ),
    ),
    "topup": Plan(
        key="topup",
        name="AI Top-Up",
        price_kobo=100000,  # ₦1,000 → 600 queries
        duration_days=365,
        query_quota=600,
        storage_bytes=0,
        tagline="More AI questions when you run out. Stacks on any pass.",
    ),
    "topup_mini": Plan(
        key="topup_mini",
        name="Mini Top-Up",
        price_kobo=50000,  # ₦500 → 250 queries
        duration_days=365,
        query_quota=250,
        storage_bytes=0,
        tagline="A lighter top-up when 250 is enough.",
    ),
}

# Paid tiers shown in the paywall (plus / pro).
PAYWALL_ORDER = ["plus", "pro"]
# Tiers shown on the public /pricing page.
PUBLIC_ORDER = ["free", "plus", "pro", "topup", "topup_mini"]

PAID_PLAN_KEYS = {key for key, plan in PLANS.items() if plan.price_kobo > 0}


def get_plan(key: str) -> Plan:
    plan = PLANS.get(key)
    if plan is None:
        raise KeyError(f"Unknown plan: {key}")
    return plan


def paid_plans() -> list[Plan]:
    return [PLANS[key] for key in PAYWALL_ORDER if key in PLANS]


def public_plans() -> list[Plan]:
    return [PLANS[key] for key in PUBLIC_ORDER if key in PLANS]
