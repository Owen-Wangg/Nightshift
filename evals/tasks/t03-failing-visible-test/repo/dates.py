"""Business-day arithmetic."""

import datetime


def add_business_days(start, n):
    if n < 0:
        raise ValueError("n must be zero or more")
    current = start
    remaining = n
    while remaining > 0:
        current += datetime.timedelta(days=1)
        if current.weekday() != 6:
            remaining -= 1
    return current
