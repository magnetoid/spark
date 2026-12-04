"""Sensitive features pass two switches: the install allows the feature (`Settings`, from the
environment or Settings → Connectors → Sensitive features), and a brand owner turned it on for
their brand (`brand.agent_config["sensitive"][feature]`). Either one off is a kill switch."""

from __future__ import annotations

from spark.config import get_settings
from spark.models import Brand

INSTALL_SWITCH = {"comment_dm": "allow_comment_dm", "boost": "allow_boost"}
LABEL = {"comment_dm": "Comment messages", "boost": "Boosts"}


def install_allows(feature: str) -> bool:
    return bool(getattr(get_settings(), INSTALL_SWITCH[feature], False))


def brand_allows(brand: Brand, feature: str) -> bool:
    sensitive = (brand.agent_config or {}).get("sensitive") or {}
    return isinstance(sensitive, dict) and sensitive.get(feature) is True


def allowed(brand: Brand, feature: str) -> bool:
    return install_allows(feature) and brand_allows(brand, feature)


def set_brand(brand: Brand, feature: str, on: bool) -> None:
    cfg = dict(brand.agent_config or {})
    cfg["sensitive"] = {**(cfg.get("sensitive") or {}), feature: bool(on)}
    brand.agent_config = cfg
