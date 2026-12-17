"""Universal Credit award calculator. Ordinary code, no model.

Every amount in a reply comes from here. Used by the seed script, the MCP `calculate_award` tool,
the tests and the eval answer key. All money is whole pence (int). Figures live in config/rates.json.

Rules in scope
  1. Standard allowance from age and partner (single/couple, under/over 25).
  2. Child amount for each child.
  3. Housing: the monthly rent as given (no local housing allowance cap, no non-dependant deductions).
  4. LCWRA amount (higher or lower) only when work capability is 'lcwra'.
  5. Work allowance only with LCW, LCWRA or children: £427 with housing costs, £710 without.
  6. Earnings deduction: 55% of earnings above the work allowance (of all earnings if none).
  7. Other deductions (advances, overpayments) subtracted at the end.
  8. Total never below zero.

Rules left out on purpose (the test messages must avoid them; also listed in docs/risks.md)
  - First-child amount for children born before 6 April 2017
  - Disabled child amounts
  - Carer amount
  - Childcare costs
  - Surplus earnings
  - Transitional protection
  - Benefit cap
  - Minimum income floor
  - Pre-2017 LCW amount
  - Capital / savings reductions
  - Partner's own health status (only the claimant's work capability is modelled)
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

Pence = int
WorkCapability = Literal["none", "assessment_pending", "lcw", "lcwra"]
LcwraRate = Literal["higher", "lower"]

DEFAULT_RATES_PATH = Path(__file__).resolve().parent.parent / "config" / "rates.json"
WORK_CAPABILITIES = ("none", "assessment_pending", "lcw", "lcwra")


@dataclass(frozen=True)
class Rates:
    """Loaded from config/rates.json. All amounts in pence."""

    tax_year: str
    standard_single_under_25: Pence
    standard_single_25_plus: Pence
    standard_couple_under_25: Pence
    standard_couple_25_plus: Pence
    child: Pence
    lcwra_higher: Pence
    lcwra_lower: Pence
    work_allowance_with_housing: Pence
    work_allowance_without_housing: Pence
    taper_rate: float  # 0.55
    rent_evidence_threshold: Pence  # project rule


@dataclass(frozen=True)
class Circumstances:
    """Everything the calculator needs, taken from a claimant row."""

    age: int
    partner_age: int | None
    children: int
    housing_costs: Pence
    earnings: Pence
    work_capability: WorkCapability
    lcwra_rate: LcwraRate | None
    other_deductions: list[tuple[str, Pence]] = field(default_factory=list)


@dataclass(frozen=True)
class WhatIf:
    """Hypothetical changes for calculate_award. Only rent and earnings."""

    housing_costs: Pence | None = None
    earnings: Pence | None = None


@dataclass(frozen=True)
class Line:
    name: str  # "Standard allowance", "LCWRA amount", ...
    amount: Pence  # positive for amounts added, negative for deductions
    reason: str  # "single, 25 or over"


@dataclass(frozen=True)
class Breakdown:
    lines: list[Line]
    work_allowance: Pence
    work_allowance_reason: str  # "LCW", "LCWRA", "children" or "none"
    earnings: Pence
    earnings_deduction: Pence
    total: Pence  # never below 0
    rates_version: str

    def line(self, name: str) -> Line:
        return next(l for l in self.lines if l.name == name)

    def as_dict(self) -> dict:
        """JSON-ready form, for the MCP tool and the answer key."""
        return asdict(self)


class CalculatorError(ValueError):
    """Bad input: the calculator refuses rather than guessing."""


# ------------------------------------------------------------------ rates
def load_rates(path: str | Path = DEFAULT_RATES_PATH) -> Rates:
    data = json.loads(Path(path).read_text())
    amounts = data["amounts"]
    pence_fields = [f for f in Rates.__dataclass_fields__ if f not in ("tax_year", "taper_rate")]
    missing = [f for f in pence_fields if f not in amounts]
    if missing:
        raise CalculatorError(f"rates file is missing: {', '.join(missing)}")
    values = {}
    for name in pence_fields:
        pence = amounts[name]["pence"]
        if not isinstance(pence, int) or pence < 0:
            raise CalculatorError(f"rate {name} must be a whole number of pence >= 0, got {pence!r}")
        values[name] = pence
    taper = data["taper_rate"]["value"]
    if not 0 < taper < 1:
        raise CalculatorError(f"taper_rate must be between 0 and 1, got {taper!r}")
    return Rates(tax_year=data["tax_year"], taper_rate=taper, **values)


# ------------------------------------------------------------------ helpers
def age_on(born: date, on: date) -> int:
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _to_date(value: date | str) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def circumstances_for(
    claimant_row: dict, on: date, other_deductions: list[tuple[str, Pence]] | None = None
) -> Circumstances:
    """Build Circumstances from a claimants row (dict or sqlite3.Row), with ages as at `on`."""
    row = dict(claimant_row)
    partner_dob = row.get("partner_date_of_birth")
    return Circumstances(
        age=age_on(_to_date(row["date_of_birth"]), on),
        partner_age=age_on(_to_date(partner_dob), on) if partner_dob else None,
        children=row["children"],
        housing_costs=row["housing_costs"],
        earnings=row["earnings"],
        work_capability=row["work_capability"],
        lcwra_rate=row["lcwra_rate"],
        other_deductions=list(other_deductions or []),
    )


def _validate(c: Circumstances) -> None:
    if c.age < 16 or (c.partner_age is not None and c.partner_age < 16):
        raise CalculatorError("ages must be 16 or over")
    for name in ("children", "housing_costs", "earnings"):
        value = getattr(c, name)
        if not isinstance(value, int) or value < 0:
            raise CalculatorError(f"{name} must be a whole number >= 0 (money in pence), got {value!r}")
    if c.work_capability not in WORK_CAPABILITIES:
        raise CalculatorError(f"unknown work_capability {c.work_capability!r}")
    if (c.work_capability == "lcwra") != (c.lcwra_rate is not None):
        raise CalculatorError("lcwra_rate must be set exactly when work_capability is 'lcwra'")
    if c.lcwra_rate not in (None, "higher", "lower"):
        raise CalculatorError(f"unknown lcwra_rate {c.lcwra_rate!r}")
    for label, amount in c.other_deductions:
        if not isinstance(amount, int) or amount < 0:
            raise CalculatorError(f"deduction {label!r} must be whole pence >= 0, got {amount!r}")


def _taper(amount: Pence, rate: float) -> Pence:
    """rate × amount, rounded to the nearest penny (half up), using exact decimal arithmetic."""
    return int((Decimal(amount) * Decimal(str(rate))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _gbp(pence: Pence) -> str:
    return f"£{pence / 100:,.2f}"


# ------------------------------------------------------------------ calculate
def calculate(c: Circumstances, rates: Rates, what_if: WhatIf | None = None) -> Breakdown:
    if what_if:
        changes = {k: v for k, v in asdict(what_if).items() if v is not None}
        c = replace(c, **changes)
    _validate(c)

    lines: list[Line] = []

    # 1. Standard allowance
    if c.partner_age is None:
        if c.age < 25:
            lines.append(Line("Standard allowance", rates.standard_single_under_25, "single, under 25"))
        else:
            lines.append(Line("Standard allowance", rates.standard_single_25_plus, "single, 25 or over"))
    elif c.age < 25 and c.partner_age < 25:
        lines.append(Line("Standard allowance", rates.standard_couple_under_25, "couple, both under 25"))
    else:
        lines.append(Line("Standard allowance", rates.standard_couple_25_plus, "couple, at least one 25 or over"))

    # 2. Children
    if c.children:
        lines.append(Line("Child amount", rates.child * c.children,
                          f"{c.children} child{'ren' if c.children > 1 else ''} × {_gbp(rates.child)}"))

    # 3. Housing
    if c.housing_costs:
        lines.append(Line("Housing amount", c.housing_costs, "monthly rent"))

    # 4. LCWRA
    if c.work_capability == "lcwra":
        amount = rates.lcwra_higher if c.lcwra_rate == "higher" else rates.lcwra_lower
        lines.append(Line("LCWRA amount", amount, f"LCWRA, {c.lcwra_rate} rate"))

    # 5. Work allowance
    if c.work_capability == "lcwra":
        wa_reason = "LCWRA"
    elif c.work_capability == "lcw":
        wa_reason = "LCW"
    elif c.children:
        wa_reason = "children"
    else:
        wa_reason = "none"
    if wa_reason == "none":
        work_allowance = 0
    elif c.housing_costs:
        work_allowance = rates.work_allowance_with_housing
    else:
        work_allowance = rates.work_allowance_without_housing

    # 6. Earnings deduction
    above = max(0, c.earnings - work_allowance)
    earnings_deduction = _taper(above, rates.taper_rate)
    if c.earnings:
        if work_allowance:
            why = (f"{rates.taper_rate:.0%} of {_gbp(above)} (earnings {_gbp(c.earnings)} "
                   f"above work allowance {_gbp(work_allowance)}, {wa_reason})")
        else:
            why = f"{rates.taper_rate:.0%} of all earnings {_gbp(c.earnings)} (no work allowance)"
        lines.append(Line("Earnings deduction", -earnings_deduction, why))

    # 7. Other deductions
    for label, amount in c.other_deductions:
        lines.append(Line(f"Deduction: {label}", -amount, label))

    # 8. Never below zero
    total = max(0, sum(l.amount for l in lines))

    return Breakdown(
        lines=lines,
        work_allowance=work_allowance,
        work_allowance_reason=wa_reason,
        earnings=c.earnings,
        earnings_deduction=earnings_deduction,
        total=total,
        rates_version=rates.tax_year,
    )
