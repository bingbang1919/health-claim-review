"""Platform adapters. Use get_platform(name) to get one."""
from __future__ import annotations

from misinfo.platforms.base import Platform


def get_platform(name: str) -> Platform:
    if name == "demo":
        from misinfo.platforms.demo import DemoPlatform
        return DemoPlatform()
    if name == "x":
        raise NotImplementedError("The X adapter is milestone 2.")
    raise ValueError(f"unknown platform {name!r}")
