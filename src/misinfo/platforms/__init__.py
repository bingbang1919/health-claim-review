"""Platform adapters. Use get_platform(name) to get one."""
from __future__ import annotations

from misinfo.platforms.base import Platform


def get_platform(name: str, language: str | None = None) -> Platform:
    if name == "demo":
        from misinfo.platforms.demo import DemoPlatform
        return DemoPlatform()
    if name == "x":
        from misinfo.config import x_bearer_token
        from misinfo.platforms.x import XPlatform
        return XPlatform(x_bearer_token(), language=language)
    raise ValueError(f"unknown platform {name!r}")
