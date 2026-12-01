"""
Canonical full attribute prompt for cross-model comparison.

Use this EXACT string for SD 1.5, FLUX, and any future backend (SDXL / SD3.5)
so Experiment 1B compares models, not prompt wording.

SD 1.5 / CLIP still truncates at ~77 tokens — that truncation is the experiment.
FLUX keeps the full T5 sequence (up to max_sequence_length).
"""

from __future__ import annotations

# Seed locked for fair A/B across models
COMPARE_SEED = 42

# Full attribute prompt (longer than CLIP 77 tokens on purpose)
CANONICAL_FULL_PROMPT = (
    "Front-facing forensic facial composite portrait of an adult male, "
    "approximately mid-thirties, medium olive skin tone, oval face shape with "
    "slightly prominent cheekbones, dark brown almond-shaped eyes set average "
    "distance apart, moderately thick dark eyebrows with a gentle arch, "
    "straight medium-width nose with a rounded tip, full lips with a defined "
    "cupid's bow, short black hair parted on the left with a receding temples "
    "look, light stubble along the jawline, small mole on the left cheek below "
    "the eye, neutral closed-mouth expression, clear identity features, "
    "neutral studio lighting, plain light gray background, highly detailed "
    "facial anatomy suitable for witness identification"
)

SKETCH_STYLE_PREFIX = (
    "hand-drawn graphite pencil forensic composite sketch on white paper, "
    "front-facing, soft shading, detailed eyes nose lips, clean pencil strokes, "
    "monochrome graphite, clear identity features, no color photo"
)

NEGATIVE_PROMPT = (
    "blurry, low quality, distorted face, extra limbs, watermark, text, logo, "
    "color photo, cartoon, anime, 3d render"
)


def forensic_sketch_prompt() -> str:
    """Same attributes + graphite sketch steering (used by FLUX/SD polish path)."""
    return f"{SKETCH_STYLE_PREFIX}. {CANONICAL_FULL_PROMPT}"
