# pager

`paginate(items, page, per_page)` returns the items of one page. Pages count from 1.

- A page past the end returns an empty list.
- `page` or `per_page` below 1 raises `ValueError`.

`page_count(total, per_page)` returns how many pages `total` items need.

Run the tests: `python -m unittest discover -s tests -t .`
