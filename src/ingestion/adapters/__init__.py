"""Provider adapters for translating external voice-agent event formats."""

from src.ingestion.adapters.generic import GenericVoiceProviderAdapter, ProviderAdapterError

__all__ = ["GenericVoiceProviderAdapter", "ProviderAdapterError"]
