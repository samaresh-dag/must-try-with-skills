"""Reads config.toml, so that limits and addresses aren't buried in the code."""

import tomllib
from pathlib import Path

CONFIG = Path(__file__).with_name("config.toml")


def settings(section: str) -> dict:
    return tomllib.loads(CONFIG.read_text(encoding="utf-8"))[section]
