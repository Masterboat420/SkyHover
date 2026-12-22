"""Seeing, asking and touching from a phone. Off until the user turns it on.

The page is served on this PC only (127.0.0.1). Tailscale, if the user has it, makes it reachable
from their own devices, and nobody else's. Every phone is still paired and confirmed on the PC.
"""

from .server import PhoneServer

__all__ = ["PhoneServer"]
