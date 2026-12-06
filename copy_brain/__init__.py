"""CopyBrain Phase 1: front-end lead-acquisition self-evolving copywriting microkernel module."""

from copy_brain.config import CopyBrainConfig
from copy_brain.models import (
    AttributionScore,
    CopyMetricsInput,
    CopyRecord,
    EvolutionProposal,
    ReferenceBundle,
    ViralPatternCard,
)
from copy_brain.scheduler import CopyBrainScheduler
from copy_brain.store import CopyBrainStore
from copy_brain.writer_agent import CopyBrainWriterAgent

__all__ = [
    "AttributionScore",
    "CopyBrainConfig",
    "CopyBrainScheduler",
    "CopyBrainStore",
    "CopyBrainWriterAgent",
    "CopyMetricsInput",
    "CopyRecord",
    "EvolutionProposal",
    "ReferenceBundle",
    "ViralPatternCard",
]
