"""Claude spend tracking and caps.

Prices are USD per million tokens: (input, output, cache read, cache write).
They are a snapshot (checked 2026-11) and only drive the budget guard, so
verify them against Anthropic's pricing page and update here if they change.
Unknown models are priced like Opus 5.5 so the guard errs on the safe side.
"""
from datetime import datetime
from typing import Any, Dict

from sqlmodel import Session, select

from ..models import UsageRecord
from ..settings import settings

PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
}
DEFAULT_PRICE = PRICES["claude-opus-5-5"]


class BudgetExceeded(RuntimeError):
    pass


def cost_usd(model: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float:
    p_in, p_out, p_cr, p_cw = PRICES.get(model, DEFAULT_PRICE)
    return (inp * p_in + out * p_out + cache_read * p_cr + cache_write * p_cw) / 1_000_000


def record(db: Session, response: Any, model: str) -> None:
    """Store one call's usage. Safe on responses without usage data."""
    u = getattr(response, "usage", None)
    if u is None:
        return
    model = getattr(response, "model", None) or model
    g = lambda name: int(getattr(u, name, 0) or 0)  # noqa: E731
    row = UsageRecord(
        model=model, input_tokens=g("input_tokens"), output_tokens=g("output_tokens"),
        cache_read_tokens=g("cache_read_input_tokens"), cache_write_tokens=g("cache_creation_input_tokens"),
    )
    row.cost_usd = cost_usd(model, row.input_tokens, row.output_tokens, row.cache_read_tokens, row.cache_write_tokens)
    db.add(row)
    db.commit()


def _spent_since(db: Session, since: datetime) -> float:
    return sum(r.cost_usd for r in db.exec(select(UsageRecord).where(UsageRecord.ts >= since)).all())


def _bounds():
    now = datetime.now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0), now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def summary(db: Session) -> Dict[str, Any]:
    day, month = _bounds()
    return {
        "today": round(_spent_since(db, day), 4), "daily_cap": settings.daily_budget_usd,
        "month": round(_spent_since(db, month), 4), "monthly_cap": settings.monthly_budget_usd,
    }


def check_budget(db: Session) -> None:
    s = summary(db)
    if s["today"] >= s["daily_cap"]:
        raise BudgetExceeded(f"Daily Claude budget reached (${s['today']:.2f} of ${s['daily_cap']:.2f}). Local-only requests still work.")
    if s["month"] >= s["monthly_cap"]:
        raise BudgetExceeded(f"Monthly Claude budget reached (${s['month']:.2f} of ${s['monthly_cap']:.2f}). Local-only requests still work.")
