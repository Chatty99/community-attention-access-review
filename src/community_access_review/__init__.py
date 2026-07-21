"""Narrow, fail-closed community source prepared for access review."""

from community_access_review.collector import CollectionSummary, Collector
from community_access_review.config import RuntimeConfig
from community_access_review.models import DeletionTombstone, MinimizedObservation
from community_access_review.policy import SourcePolicy

__all__ = [
    "CollectionSummary",
    "Collector",
    "DeletionTombstone",
    "MinimizedObservation",
    "RuntimeConfig",
    "SourcePolicy",
]

__version__ = "0.1.0"
