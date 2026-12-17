"""Calculator tests. Every expected figure was worked out by hand (2026/27 rates) and is shown in
the comment above each assertion. Amounts are pence."""

from datetime import date

import pytest

from mcp_server.calculator import (
    CalculatorError,
    Circumstances,
    WhatIf,
    age_on,
    calculate,
    circumstances_for,
    load_rates,
)

RATES = load_rates()


def person(age=30, partner_age=None, children=0, rent=0, earnings=0,
           capability="none", rate=None, deductions=None) -> Circumstances:
    return Circumstances(age=age, partner_age=partner_age, children=children, housing_costs=rent,
                         earnings=earnings, work_capability=capability, lcwra_rate=rate,
                         other_deductions=deductions or [])


# ------------------------------------------------------------------ rates file
def test_rates_match_guidance_pages():
    assert RATES.tax_year == "2026/27"
    assert (RATES.standard_single_under_25, RATES.standard_single_25_plus) == (33858, 42490)
    assert (RATES.standard_couple_under_25, RATES.standard_couple_25_plus) == (52834, 66697)
    assert RATES.child == 30394
    assert (RATES.lcwra_higher, RATES.lcwra_lower) == (42980, 21726)
    assert (RATES.work_allowance_with_housing, RATES.work_allowance_without_housing) == (42700, 71000)
    assert RATES.taper_rate == 0.55


# ------------------------------------------------------------------ the 10 planned cases
def test_1_single_under_25_no_housing_no_earnings():
    # £338.58
    b = calculate(person(age=24), RATES)
    assert b.total == 33858
    assert b.line("Standard allowance").reason == "single, under 25"
    assert b.work_allowance_reason == "none"


def test_2_single_30_rent_600():
    # £424.90 + £600.00 = £1,024.90
    b = calculate(person(rent=60000), RATES)
    assert b.line("Housing amount").amount == 60000
    assert b.total == 102490


def test_3_couple_one_30_two_children_rent_800():
    # couple £666.97 + 2 × £303.94 (£607.88) + £800.00 = £2,074.85
    b = calculate(person(age=30, partner_age=23, children=2, rent=80000), RATES)
    assert b.line("Standard allowance").amount == 66697
    assert b.line("Child amount").amount == 60788
    assert b.total == 207485


def test_4_single_lcw_earnings_900_rent_500():
    # £424.90 + £500.00 = £924.90; work allowance £427 (LCW, has housing)
    # £900 − £427 = £473 above; 55% of £473 = £260.15; total £924.90 − £260.15 = £664.75
    b = calculate(person(rent=50000, earnings=90000, capability="lcw"), RATES)
    assert (b.work_allowance, b.work_allowance_reason) == (42700, "LCW")
    assert b.earnings_deduction == 26015
    assert b.total == 66475
    assert not any(l.name == "LCWRA amount" for l in b.lines)  # LCW adds no amount


def test_5_single_lcwra_higher_no_earnings():
    # £424.90 + £429.80 = £854.70
    b = calculate(person(capability="lcwra", rate="higher"), RATES)
    assert b.line("LCWRA amount").amount == 42980
    assert b.total == 85470


def test_6_single_lcwra_lower_earnings_1000_no_housing():
    # £424.90 + £217.26 = £642.16; work allowance £710 (LCWRA, no housing)
    # £1,000 − £710 = £290 above; 55% = £159.50; total £642.16 − £159.50 = £482.66
    b = calculate(person(earnings=100000, capability="lcwra", rate="lower"), RATES)
    assert b.line("LCWRA amount").amount == 21726
    assert (b.work_allowance, b.work_allowance_reason) == (71000, "LCWRA")
    assert b.earnings_deduction == 15950
    assert b.total == 48266


def test_7_assessment_pending_earnings_500():
    # £424.90; no LCWRA and no work allowance while pending
    # 55% of all £500 = £275.00; total £424.90 − £275.00 = £149.90
    b = calculate(person(earnings=50000, capability="assessment_pending"), RATES)
    assert b.work_allowance == 0
    assert not any(l.name == "LCWRA amount" for l in b.lines)
    assert b.earnings_deduction == 27500
    assert b.total == 14990


def test_8_large_earnings_total_floors_at_zero():
    # £424.90 − 55% of £3,000 (£1,650.00) is negative → £0
    b = calculate(person(earnings=300000), RATES)
    assert b.earnings_deduction == 165000
    assert b.total == 0


def test_9_what_if_new_rent_only_changes_housing():
    # rent £600 → £750: £424.90 + £750.00 = £1,174.90
    base = person(rent=60000)
    before = calculate(base, RATES)
    after = calculate(base, RATES, WhatIf(housing_costs=75000))
    assert after.line("Housing amount").amount == 75000
    assert after.total == 117490
    assert [l for l in after.lines if l.name != "Housing amount"] == \
           [l for l in before.lines if l.name != "Housing amount"]
    assert base.housing_costs == 60000  # original circumstances untouched


def test_10_advance_subtracted_after_everything_else():
    # £424.90 + 1 child £303.94 + rent £500.00 = £1,228.84; work allowance £427 (children, housing)
    # £1,000 − £427 = £573 above; 55% = £315.15 → £913.69; advance £60.00 → £853.69
    b = calculate(person(children=1, rent=50000, earnings=100000,
                         deductions=[("advance repayment", 6000)]), RATES)
    assert (b.work_allowance, b.work_allowance_reason) == (42700, "children")
    assert b.earnings_deduction == 31515
    assert b.lines[-1].name == "Deduction: advance repayment"
    assert b.lines[-1].amount == -6000
    assert b.total == 85369


# ------------------------------------------------------------------ extra edge cases
def test_couple_both_under_25():
    # £528.34
    assert calculate(person(age=22, partner_age=24), RATES).total == 52834


def test_age_25_on_birthday_uses_higher_rate():
    assert calculate(person(age=25), RATES).line("Standard allowance").amount == 42490


def test_lcw_without_housing_gets_larger_work_allowance():
    # £710 allowance; earnings £700 below it → no deduction → £424.90
    b = calculate(person(earnings=70000, capability="lcw"), RATES)
    assert b.work_allowance == 71000
    assert b.earnings_deduction == 0
    assert b.total == 42490


def test_lcwra_with_children_reason_is_lcwra():
    assert calculate(person(children=1, capability="lcwra", rate="higher"), RATES).work_allowance_reason == "LCWRA"


def test_deduction_rounds_to_nearest_penny():
    # 1p above £710 → 55% of 1p = 0.55p → rounds to 1p
    b = calculate(person(earnings=71001, capability="lcw"), RATES)
    assert b.earnings_deduction == 1


def test_deductions_cannot_take_total_below_zero():
    assert calculate(person(deductions=[("overpayment", 99999)]), RATES).total == 0


def test_what_if_earnings():
    # 55% of £100 = £55 → £424.90 − £55.00 = £369.90
    assert calculate(person(), RATES, WhatIf(earnings=10000)).total == 36990


@pytest.mark.parametrize("bad", [
    dict(capability="lcwra"),                     # LCWRA without a rate
    dict(capability="lcw", rate="higher"),        # rate without LCWRA
    dict(capability="severe"),                    # unknown status
    dict(rent=-1),                                # negative money
    dict(earnings=12.5),                          # not whole pence
    dict(deductions=[("advance", -100)]),         # negative deduction
])
def test_bad_input_refused(bad):
    with pytest.raises(CalculatorError):
        calculate(person(**bad), RATES)


# ------------------------------------------------------------------ helpers
def test_age_on_counts_birthdays():
    assert age_on(date(2001, 6, 15), date(2026, 6, 14)) == 24
    assert age_on(date(2001, 6, 15), date(2026, 6, 15)) == 25


def test_circumstances_from_claimant_row():
    row = {"date_of_birth": "1990-03-01", "partner_date_of_birth": None, "children": 1,
           "housing_costs": 50000, "earnings": 0, "work_capability": "lcwra", "lcwra_rate": "lower"}
    c = circumstances_for(row, date(2026, 12, 1), [("advance", 2500)])
    assert (c.age, c.partner_age, c.children) == (36, None, 1)
    assert c.other_deductions == [("advance", 2500)]


def test_breakdown_as_dict_is_json_ready():
    import json
    d = calculate(person(rent=60000), RATES).as_dict()
    assert json.loads(json.dumps(d))["total"] == 102490
