"""Hermes plugin entry point."""

if __package__:
    from .famulor_connector import register
else:  # pragma: no cover - imported as a top-level module (e.g. by pytest)
    from famulor_connector import register

__all__ = ["register"]
