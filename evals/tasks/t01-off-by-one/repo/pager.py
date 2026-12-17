"""Small pagination helpers."""


def page_count(total, per_page):
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    return -(-total // per_page)


def paginate(items, page, per_page):
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page must be at least 1")
    start = (page - 1) * per_page
    end = min(start + per_page, len(items) - 1)
    return list(items[start:end])
