"""AI video analysis via ffmpeg frame extraction and pluggable AI providers.

Eight providers are supported:
- ``ollama``          – local/LAN Ollama server with a vision-capable model
- ``ollama_cloud``    – Ollama Cloud API (ollama.com) with an API key
- ``moondream_cloud`` – Moondream Cloud API (api.moondream.ai)
- ``moondream_local`` – Moondream 0.5B model running on-device (no cloud)
- ``anthropic``       – Anthropic Claude API (claude.ai) with an API key
- ``openai``          – OpenAI Chat Completions API (platform.openai.com) with an API key
- ``huggingface``     – Hugging Face Inference Providers (router.huggingface.co), any
  vision model it serves, billed to the Hugging Face account behind its token
- ``replicate``       – Replicate's official vision models (replicate.com), billed to
  the Replicate account behind its API token

Use :func:`create_analyzer` to instantiate the right provider from config.

This was a single 5,200-line module until it became a package; the split is
along the seams it already had. :mod:`.base` holds everything that is the
same whichever provider is configured — frame extraction, prompt assembly,
the vision/security layers, verdict handling — and each provider module
holds only what differs about talking to that one API. :mod:`.factory`
chooses between them. The provider modules depend on :mod:`.base` and on
nothing else in the package, so a provider can be read, changed or added
without reading the other seven.

What this module re-exports is the package's public surface — the eight
analyzer classes, :class:`BaseAnalyzer`, :class:`AnalysisResult`,
:class:`SecurityLayerSettings`, :func:`create_analyzer` — plus the
model-catalog names the old module happened to pass through. That covers
every import anything in this repo makes, which is why the split needed no
caller changes. It is deliberately *not* everything the old module had at
module scope: its private constants, the ``_build_*`` helpers and
``_MoondreamDetectionMixin`` now belong to the submodule that owns them,
and a test wanting one should import it from there.
"""

from __future__ import annotations

# Re-exported for the contract documented in model_catalog.py: that module
# was split out of this one, and `from .analyzer import lookup_model_pricing`
# (and friends) keeps working rather than every caller having to move.
from ..model_catalog import (
    _ANTHROPIC_DATED_SNAPSHOT_RE,
    _ANTHROPIC_FALLBACK_MODELS,
    _OPENAI_DATED_SNAPSHOT_RE,
    _OPENAI_FALLBACK_MODELS,
    _OPENAI_STRUCTURED_OUTPUT_SCHEMA,
    _anthropic_supports_structured_output,
    _openai_model_rank,
    _vision_model_score,
    is_openai_vision_model,
    is_vision_model,
    lookup_model_pricing,
)
from .anthropic_provider import AnthropicAnalyzer
from .base import AnalysisResult, BaseAnalyzer, SecurityLayerSettings
from .factory import AnalyzerSettings, ProviderCredentials, create_analyzer
from .failure_notes import NoFramesError
from .huggingface_provider import HuggingFaceAnalyzer
from .moondream_provider import MoondreamCloudAnalyzer, MoondreamLocalAnalyzer
from .ollama_provider import ClipAnalyzer, OllamaCloudAnalyzer
from .openai_provider import OpenAIAnalyzer
from .replicate_provider import ReplicateAnalyzer

__all__ = [
    "_ANTHROPIC_DATED_SNAPSHOT_RE",
    "_ANTHROPIC_FALLBACK_MODELS",
    "_OPENAI_DATED_SNAPSHOT_RE",
    "_OPENAI_FALLBACK_MODELS",
    "_OPENAI_STRUCTURED_OUTPUT_SCHEMA",
    "AnalysisResult",
    "AnalyzerSettings",
    "AnthropicAnalyzer",
    "BaseAnalyzer",
    "ClipAnalyzer",
    "HuggingFaceAnalyzer",
    "MoondreamCloudAnalyzer",
    "MoondreamLocalAnalyzer",
    "NoFramesError",
    "OllamaCloudAnalyzer",
    "OpenAIAnalyzer",
    "ProviderCredentials",
    "ReplicateAnalyzer",
    "SecurityLayerSettings",
    "_anthropic_supports_structured_output",
    "_openai_model_rank",
    "_vision_model_score",
    "create_analyzer",
    "is_openai_vision_model",
    "is_vision_model",
    "lookup_model_pricing",
]
