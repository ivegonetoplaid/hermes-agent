"""Small profile-scoped Matrix setting parsers shared by adapter siblings."""

from typing import Any, Callable, TypeVar

from gateway.platforms._shared import get_scoped_secret


Number = TypeVar("Number", int, float)


def env_number(name: str, default: Number, cast: Callable[[str], Number]) -> Number:
    """Parse a profile-scoped numeric setting and retain its declared default on invalid input."""
    try:
        return cast(get_scoped_secret(name, str(default)))
    except (TypeError, ValueError):
        return default


def bounded_number(value: Any, default: Number, cast: Callable[[Any], Number], low: Number, high: Number) -> Number:
    """Parse and clamp a numeric config value."""
    try:
        return max(low, min(high, cast(value)))
    except (TypeError, ValueError):
        return default
