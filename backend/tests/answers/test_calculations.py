"""Module 13: the deterministic calculation engine (Decimal, nulls, zero denominators, rounding)."""

from decimal import Decimal

from app.ai.answers.services import calculations as calc
from app.ai.answers.services.calculations import CalcStatus, Direction, to_decimal

D = Decimal


def test_percentage_change_matches_the_documented_formula() -> None:
    result = calc.percentage_change(D(142000), D(125000))
    assert result.status == CalcStatus.OK and result.value == D("13.60")


def test_absolute_difference_is_exact_and_signed() -> None:
    assert calc.absolute_difference(D(142000), D(125000)).value == D(17000)
    assert calc.absolute_difference(D("10.10"), D("12.35")).value == D("-2.25")


def test_zero_previous_value_gives_undefined_never_a_number() -> None:
    result = calc.percentage_change(D(500), D(0))
    assert result.status == CalcStatus.UNDEFINED and result.value is None and "zero" in (result.reason or "")
    change = calc.compare(D(500), D(0))
    assert change.absolute_change.value == D(500) and change.direction == Direction.INCREASE
    assert change.percentage_change.status == CalcStatus.UNDEFINED


def test_ratio_and_contribution_never_invent_a_denominator() -> None:
    assert calc.ratio(D(1), D(0)).status == CalcStatus.UNDEFINED
    assert calc.ratio(D(1), None).status == CalcStatus.UNDEFINED
    assert calc.ratio(None, D(4)).status == CalcStatus.MISSING
    assert calc.ratio(D(1), D(3)).value == D("0.3333")
    assert calc.percentage_of(D(5), D(0)).status == CalcStatus.UNDEFINED


def test_negative_values() -> None:
    # Dividing by |previous| keeps the sign meaning "up": -100 -> -50 is an increase of 50%.
    assert calc.percentage_change(D(-50), D(-100)).value == D("50.00")
    assert calc.compare(D(-50), D(-100)).direction == Direction.INCREASE
    assert calc.percentage_change(D(-150), D(100)).value == D("-250.00")
    assert calc.total([D(-5), D(3)]).value == D(-2)
    # Shares of a total that mixes signs are not meaningful: none are produced.
    assert calc.contributions([D(-5), D(10)]).total.status == CalcStatus.UNDEFINED


def test_decimal_precision_is_preserved() -> None:
    values = [D("0.1"), D("0.2"), D("1234567890.123456789")]
    assert calc.total(values).value == D("1234567890.423456789")
    assert to_decimal(0.1) == D("0.1")  # floats go through their shortest text, not binary expansion
    assert calc.total([to_decimal(0.1), to_decimal(0.2)]).value == D("0.3")


def test_large_integers_are_exact() -> None:
    big = 2**63 + 11
    values = [to_decimal(str(big)), to_decimal(str(big))]
    assert calc.total(values).value == D(2 * big)
    assert calc.absolute_difference(D(big + 1), D(big)).value == D(1)


def test_rounding_is_half_up_at_documented_places() -> None:
    assert calc.quantize(D("2.345"), 2) == D("2.35")
    assert calc.quantize(D("-2.345"), 2) == D("-2.35")
    assert calc.average([D(1), D(2), D(2)]).value == D("1.6667")
    assert calc.percentage_change(D(2), D(3)).value == D("-33.33")
    assert calc.percentage_of(D(1), D(8)).value == D("12.50")


def test_nulls_are_missing_not_zero() -> None:
    values = [D(10), None, D(20)]
    total = calc.total(values)
    assert total.value == D(30) and total.missing_count == 1 and total.count == 2
    assert calc.average(values).value == D(15)  # not 10: the null is excluded, not counted as 0
    assert calc.total([None, None]).status == CalcStatus.MISSING
    assert calc.minimum([None]).status == CalcStatus.MISSING
    assert calc.count([0, None, 0]).value == D(2)  # zero is a value
    assert calc.percentage_change(None, D(10)).status == CalcStatus.MISSING
    assert calc.compare(D(10), None).direction == Direction.UNDEFINED
    assert calc.contributions([D(1), None]).total.status == CalcStatus.MISSING


def test_min_max_count_and_contributions() -> None:
    values = [D(30), D(10), D(60)]
    assert calc.minimum(values).value == D(10) and calc.maximum(values).value == D(60)
    shares = calc.contributions(values)
    assert shares.total.value == D(100)
    assert [p.share.value for p in shares.parts] == [D("30.00"), D("10.00"), D("60.00")]
    assert calc.compare(D(5), D(5)).direction == Direction.NO_CHANGE


def test_non_numbers_are_missing() -> None:
    assert to_decimal(None) is None and to_decimal(True) is None and to_decimal("abc") is None
    assert to_decimal("NaN") is None and to_decimal(float("inf")) is None
    assert to_decimal("125000.10") == D("125000.10") and to_decimal(7) == D(7)
