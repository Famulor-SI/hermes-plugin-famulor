"""Famulor API v1 tools for Hermes Agent."""

from __future__ import annotations

from typing import Any

from .client import FamulorClient
from .hooks import pre_tool_call
from .tools import REQUIRES_ENV, TOOLS, available
from .webhook import verify_signature

__version__ = "0.1.0"


def register(ctx: Any) -> None:
    ctx.register_hook("pre_tool_call", pre_tool_call)
    for name, schema, handler in TOOLS:
        ctx.register_tool(
            name=name,
            toolset="famulor",
            schema=schema,
            handler=handler,
            check_fn=available,
            requires_env=REQUIRES_ENV,
            description=schema["description"],
            emoji="📞",
        )


__all__ = ["FamulorClient", "register", "verify_signature"]
