"""Local runtime configuration with no secret defaults."""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field

from community_access_review.policy import SourcePolicy

_ENABLE_PHRASE = "I_HAVE_WRITTEN_APPROVAL"


class ConfigurationError(ValueError):
    """Required local configuration is missing or unsafe."""


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    client_id: str
    client_secret: str = field(repr=False)
    user_agent: str
    author_hmac_key: bytes = field(repr=False)
    policy: SourcePolicy

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> RuntimeConfig:
        values = os.environ if environment is None else environment
        if values.get("REDDIT_API_LIVE_ENABLED") != _ENABLE_PHRASE:
            raise ConfigurationError("live_access_not_explicitly_enabled")

        approval_reference = _required(values, "REDDIT_APPROVAL_REFERENCE")
        client_id = _required(values, "REDDIT_CLIENT_ID")
        client_secret = _required(values, "REDDIT_CLIENT_SECRET")
        user_agent = _required(values, "REDDIT_USER_AGENT")
        _reject_control_characters(client_id, "reddit_client_id")
        _reject_control_characters(client_secret, "reddit_client_secret")
        _reject_control_characters(user_agent, "reddit_user_agent")
        if len(user_agent) < 12 or "change" in user_agent.lower():
            raise ConfigurationError("descriptive_user_agent_required")

        raw_key = _required(values, "REDDIT_AUTHOR_HMAC_KEY_HEX")
        try:
            hmac_key = bytes.fromhex(raw_key)
        except ValueError as exc:
            raise ConfigurationError("author_hmac_key_not_hex") from exc
        if len(hmac_key) < 32:
            raise ConfigurationError("author_hmac_key_too_short")

        return cls(
            client_id=client_id,
            client_secret=client_secret,
            user_agent=user_agent,
            author_hmac_key=hmac_key,
            policy=SourcePolicy(
                live_enabled=True,
                approval_reference=approval_reference,
            ),
        )


def _required(values: Mapping[str, str], name: str) -> str:
    value = values.get(name, "").strip()
    if not value:
        raise ConfigurationError(f"missing_{name.lower()}")
    return value


def _reject_control_characters(value: str, name: str) -> None:
    if any(unicodedata.category(character) == "Cc" for character in value):
        raise ConfigurationError(f"{name}_contains_control_character")
