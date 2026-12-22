import os
from dataclasses import dataclass
from importlib.metadata import version

from .constants import DEFAULT_BASE_URL, CachedToken

USER_AGENT: str = f"peppy/{version('peppy')}"


def normalize_base_url(url: str) -> str:
    """The URL with exactly one "/" at the end."""
    return url.rstrip("/") + "/"


@dataclass(frozen=True)
class Connection:
    """Where pephubclient calls PEPhub, and the headers it sends."""

    base_url: str  # ends with "/"
    headers: dict[str, str]


def resolve_connection(stored: CachedToken | None) -> Connection:
    """
    Decide the base URL and headers for calls to PEPhub.

    The base URL is `PEPHUB_BASE_URL` if set, else the URL stored at sign-in,
    else the default. A stored token is sent as `Authorization: Bearer <jwt>`,
    but only to the server it was stored for; otherwise calls are anonymous.

    Args:
        stored: The stored sign-in, or None.

    Returns:
        The connection to use.
    """
    stored_base = normalize_base_url(stored.base_url if stored else DEFAULT_BASE_URL)
    base = normalize_base_url(os.getenv("PEPHUB_BASE_URL") or stored_base)
    headers = {"User-Agent": USER_AGENT}
    if stored and stored.token and base == stored_base:
        headers["Authorization"] = f"Bearer {stored.token}"
    return Connection(base, headers)
