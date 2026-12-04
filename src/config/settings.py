"""Validated runtime configuration for bounded memory management."""

import os
from pydantic import BaseModel, Field, ValidationError


class MemoryConfig(BaseModel):
    """Bounded memory configuration with strict positive-integer validation."""

    max_contexts: int = Field(default=2000, ge=1)
    max_fingerprints: int = Field(default=50000, ge=1)
    lock_stripes: int = Field(default=1024, ge=1)
    max_quarantined_mem: int = Field(default=1000, ge=1)


def _parse_positive_int(env_name: str, default: int) -> int:
    raw = os.environ.get(env_name)
    if raw is None or raw.strip() == "":
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid configuration for {env_name}: expected integer, got {raw!r}.") from exc
    if val < 1:
        raise ValueError(f"Invalid configuration for {env_name}: must be >= 1, got {val}.")
    return val


def get_memory_config() -> MemoryConfig:
    """Load and validate bounded-memory settings from environment variables."""
    try:
        return MemoryConfig(
            max_contexts=_parse_positive_int("SENTINEL_MAX_CONTEXTS", 2000),
            max_fingerprints=_parse_positive_int("SENTINEL_MAX_FINGERPRINTS", 50000),
            lock_stripes=_parse_positive_int("SENTINEL_LOCK_STRIPES", 1024),
            max_quarantined_mem=_parse_positive_int("SENTINEL_MAX_QUARANTINED_MEM", 1000),
        )
    except ValidationError as exc:
        raise ValueError(f"Invalid bounded memory configuration: {exc}") from exc
