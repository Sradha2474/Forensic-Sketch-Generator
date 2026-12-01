"""
Generate forensic sketches from the SAME canonical attribute prompt on every
locally available backend (fair Experiment 1B comparison).

  python scripts/generate_compare_same_prompt.py

Available now:
  - sd15   → Stable Diffusion v1.5 (CLIP truncates ~77 tokens)
  - flux   → FLUX.1-schnell NF4 via scripts/generate_flux_4gb.py (4GB path)

Not wired in this repo yet (skipped with a note):
  - sdxl, sd3 / sd3.5
"""

from __future__ import annotations

import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("compare_same_prompt")

OUT = ROOT / "outputs" / "compare_same_prompt"
OUT.mkdir(parents=True, exist_ok=True)


def _write_prompt_card() -> Path:
    from ai.canonical_compare_prompt import (
        CANONICAL_FULL_PROMPT,
        COMPARE_SEED,
        forensic_sketch_prompt,
    )

    card = OUT / "PROMPT.txt"
    card.write_text(
        "\n".join(
            [
                f"seed={COMPARE_SEED}",
                f"chars={len(CANONICAL_FULL_PROMPT)}",
                "",
                "=== CANONICAL_FULL_PROMPT ===",
                CANONICAL_FULL_PROMPT,
                "",
                "=== forensic_sketch_prompt() ===",
                forensic_sketch_prompt(),
                "",
            ]
        ),
        encoding="utf-8",
    )
    logger.info("Wrote %s", card)
    return card


def run_sd15() -> Path:
    import torch

    from ai.canonical_compare_prompt import (
        CANONICAL_FULL_PROMPT,
        COMPARE_SEED,
        NEGATIVE_PROMPT,
        forensic_sketch_prompt,
    )
    from ai.image_generator import get_generator
    from ai.sketch_processor import apply_pencil_sketch
    from utils.config import settings

    # Match FLUX polish path: same attribute text, seed locked
    settings.seed = COMPARE_SEED
    prompt = forensic_sketch_prompt()
    logger.info(
        "SD1.5 | seed=%s | prompt_chars=%s (CLIP will truncate)",
        COMPARE_SEED,
        len(prompt),
    )
    logger.info("CUDA=%s", torch.cuda.is_available())

    # Free FLUX if anything left on GPU
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    gen = get_generator()
    gen.load()
    face, sketch = gen.generate_forensic_sketch(
        face_prompt=CANONICAL_FULL_PROMPT,
        sketch_prompt=prompt,
        face_negative=NEGATIVE_PROMPT,
        sketch_negative=NEGATIVE_PROMPT,
        seed=COMPARE_SEED,
    )
    polished = apply_pencil_sketch(sketch)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = OUT / f"sd15_full_prompt_sketch_{COMPARE_SEED}_{stamp}.png"
    polished.save(path)
    face_path = OUT / f"sd15_full_prompt_face_{COMPARE_SEED}_{stamp}.png"
    face.save(face_path)
    logger.info("SD1.5 face → %s", face_path)
    logger.info("SD1.5 sketch → %s", path)
    gen.unload()
    return path


def run_flux() -> Path | None:
    """Reuse 4GB FLUX path; embeds must match canonical prompt."""
    from ai.canonical_compare_prompt import COMPARE_SEED

    env = {
        **dict(**{k: v for k, v in __import__("os").environ.items()}),
        "FLUX_SEED": str(COMPARE_SEED),
        "TMP": r"E:\pip-tmp",
        "TEMP": r"E:\pip-tmp",
    }
    py = str(ROOT / ".venv" / "Scripts" / "python.exe")
    script = str(ROOT / "scripts" / "generate_flux_4gb.py")
    for phase in ("encode", "denoise", "decode"):
        logger.info("FLUX phase %s …", phase)
        r = subprocess.run([py, script, phase], cwd=str(ROOT), env=env)
        if r.returncode != 0:
            logger.error("FLUX phase %s failed (%s)", phase, r.returncode)
            return None

    # Copy newest flux sketch into compare folder
    outputs = ROOT / "outputs"
    candidates = sorted(
        outputs.glob(f"flux_full_prompt_sketch_{COMPARE_SEED}_*.png"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        return None
    dest = OUT / candidates[0].name.replace("flux_", "flux_")
    dest.write_bytes(candidates[0].read_bytes())
    # also keep a stable alias
    alias = OUT / f"flux_full_prompt_sketch_{COMPARE_SEED}_compare.png"
    alias.write_bytes(candidates[0].read_bytes())
    logger.info("FLUX sketch → %s", alias)
    return alias


def main() -> int:
    _write_prompt_card()
    logger.info(
        "Backends: sd15=YES | flux=YES (4GB script) | sdxl=NO | sd3/sd3.5=NO (not wired)"
    )

    sd_path = run_sd15()
    print(f"SD15={sd_path}")

    # Optional: skip flux if user only needs SD and already has flux — still regenerate
    # for same-session fairness with encode from shared prompt module
    flux_path = run_flux()
    print(f"FLUX={flux_path}")

    print(f"DIR={OUT}")
    print("SKIPPED=sdxl,sd3,sd3.5 (not implemented in model_router)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
