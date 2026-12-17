"""Money in text. Amounts are pence everywhere in code; claimants read pounds."""

from __future__ import annotations

import re

_AMOUNT = re.compile(r"£\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{2}))?")


def amounts_in(text: str | None) -> list[int]:
    """Every £ amount in the text, in pence, in order: '£1,074.90' -> 107490, '£45' -> 4500."""
    return [int(pounds.replace(",", "")) * 100 + int(pence or 0) for pounds, pence in _AMOUNT.findall(text or "")]


def gbp(pence: int) -> str:
    """107490 -> '£1,074.90'."""
    sign = "-" if pence < 0 else ""
    return f"{sign}£{abs(pence) // 100:,}.{abs(pence) % 100:02d}"
