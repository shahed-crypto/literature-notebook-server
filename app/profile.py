"""Reader details asked at sign-up: institution, department, passing year."""

MIN_YEAR, MAX_YEAR = 1980, 2045


def clean_text(value, limit: int) -> str | None:
    t = " ".join((value or "").split())[:limit] if isinstance(value, str) else ""
    return t or None


def clean_year(value) -> int | None:
    try:
        y = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return y if MIN_YEAR <= y <= MAX_YEAR else None
