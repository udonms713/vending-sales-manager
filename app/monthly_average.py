"""Exact calendar-month denominator and final-only half-up rounding."""
from calendar import monthrange
from datetime import date
from fractions import Fraction


def month_number(day):
    return (day.year - 1) * 12 + day.month - 1


def month_numbers(start, end):
    return range(month_number(start), month_number(end) + 1)


def _half_up(value):
    value = Fraction(value)
    whole, remainder = divmod(abs(value.numerator), value.denominator)
    rounded = whole + (2 * remainder >= value.denominator)
    return str(-rounded if value < 0 else rounded)


def values(amount, quantity, start, end, recorded_months, *, quantities=None):
    """A recorded month contributes its selected inclusive days/calendar days.

    Presence is supplied by the canonical saved-record predicate, independent
    of graph granularity or whether that month allocated a positive quantity.
    Amount/quantity are the caller's existing raw selected totals.
    """
    numbers = {int(value[:4]) * 12 + int(value[5:7]) - 13
               if isinstance(value, str) else value for value in recorded_months}
    denominator = Fraction(0)
    months = []
    for number in sorted(numbers):
        year, month = divmod(number, 12)
        year += 1
        month += 1
        days = monthrange(year, month)[1]
        left = max(start, date(year, month, 1))
        right = min(end, date(year, month, days))
        if left > right:
            continue
        denominator += Fraction((right - left).days + 1, days)
        months.append(f'{year:04d}-{month:02d}')
    result = {
        'has_data': bool(denominator),
        'amount': _half_up(Fraction(amount) / denominator) if denominator else None,
        'quantity': _half_up(Fraction(quantity) / denominator) if denominator else None,
        'equivalent_months_exact': {'numerator': str(denominator.numerator),
                                    'denominator': str(denominator.denominator)},
        'record_months': months,
    }
    if quantities is not None:
        result['quantities'] = {unit: _half_up(Fraction(value) / denominator) if denominator else None
                                for unit, value in quantities.items()}
    return result
