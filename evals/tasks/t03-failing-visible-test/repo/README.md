# dates

`add_business_days(start, n)` returns the date `n` business days after `start` (a `datetime.date`).
Business days are Monday to Friday; there are no holidays. `n` is zero or more.

- `n == 0` returns `start` unchanged, even when `start` is a weekend day.
- The count starts on the next day, so Friday plus 1 is Monday and Saturday plus 1 is Monday.

Run the tests: `python -m unittest discover -s tests -t .`
