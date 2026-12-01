"""
FLUX NF4 on RTX 3050 4GB — three isolated phases (separate memory domains).

  python scripts/generate_flux_4gb.py          # runs encode → denoise → decode
  python scripts/generate_flux_4gb.py encode
  python scripts/generate_flux_4gb.py denoise
  python scripts/generate_flux_4gb.py decode
"""

from __future__ import annotations

import gc
import logging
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
logger = logging.getLogger("flux_4gb")

LOCAL = Path(r"E:\flux-nf4-local")
CACHE = ROOT / "model_cache" / "flux_4gb_run"
CACHE.mkdir(parents=True, exist_ok=True)
EMBEDS_PATH = CACHE / "prompt_embeds.pt"
LATENTS_PATH = CACHE / "latents.pt"

from ai.canonical_compare_prompt import (
    CANONICAL_FULL_PROMPT as FULL_PROMPT,
    COMPARE_SEED,
    SKETCH_STYLE_PREFIX as SKETCH_STYLE,
)

WIDTH = HEIGHT = 256
STEPS = 4
SEED = int(__import__("os").environ.get("FLUX_SEED", str(COMPARE_SEED)))
SEQ_LEN = 256


def _free() -> None:
    gc.collect()
    import torch

    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.ipc_collect()


def phase_encode() -> None:
    import torch
    from diffusers import FluxPipeline

    prompt = f"{SKETCH_STYLE}. {FULL_PROMPT}"
    _free()
    logger.info("ENCODE: loading text encoders from %s", LOCAL)
    pipe = FluxPipeline.from_pretrained(
        str(LOCAL),
        transformer=None,
        vae=None,
        torch_dtype=torch.float16,
        low_cpu_mem_usage=True,
    )
    # BnB NF4 T5 lands on CUDA; move CLIP there too for encode_prompt
    enc_device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if pipe.text_encoder is not None:
        pipe.text_encoder.to(enc_device)
    with torch.inference_mode():
        prompt_embeds, pooled_prompt_embeds, _ = pipe.encode_prompt(
            prompt=prompt,
            prompt_2=None,
            device=enc_device,
            num_images_per_prompt=1,
            max_sequence_length=SEQ_LEN,
        )
    torch.save(
        {
            "prompt_embeds": prompt_embeds.cpu(),
            "pooled_prompt_embeds": pooled_prompt_embeds.cpu(),
            "prompt": prompt,
        },
        EMBEDS_PATH,
    )
    logger.info("ENCODE: saved %s shapes %s %s", EMBEDS_PATH, tuple(prompt_embeds.shape), tuple(pooled_prompt_embeds.shape))


def phase_denoise() -> None:
    import torch
    from diffusers import FlowMatchEulerDiscreteScheduler, FluxTransformer2DModel
    from diffusers.pipelines.flux.pipeline_flux import calculate_shift, retrieve_timesteps

    data = torch.load(EMBEDS_PATH, map_location="cpu", weights_only=False)
    prompt_embeds = data["prompt_embeds"]
    pooled = data["pooled_prompt_embeds"]
    _free()

    logger.info("DENOISE: loading transformer (fills ~4GB VRAM)")
    transformer = FluxTransformer2DModel.from_pretrained(
        str(LOCAL), subfolder="transformer", torch_dtype=torch.float16, low_cpu_mem_usage=True
    ).eval()
    device = next(transformer.parameters()).device
    logger.info("transformer on %s free_vram=%.2fGB", device, torch.cuda.mem_get_info()[0] / 1024**3)

    from diffusers.pipelines.flux.pipeline_flux import FluxPipeline

    scheduler = FlowMatchEulerDiscreteScheduler.from_pretrained(str(LOCAL), subfolder="scheduler")
    generator = torch.Generator(device="cpu").manual_seed(SEED)

    num_channels = transformer.config.in_channels // 4
    vae_scale = 8
    height_lat = 2 * (HEIGHT // (vae_scale * 2))
    width_lat = 2 * (WIDTH // (vae_scale * 2))
    shape = (1, num_channels, height_lat, width_lat)
    latents = torch.randn(shape, generator=generator, dtype=torch.float16)
    latents = FluxPipeline._pack_latents(latents, 1, num_channels, height_lat, width_lat).to(device)

    prompt_embeds = prompt_embeds.to(device, dtype=torch.float16)
    pooled = pooled.to(device, dtype=torch.float16)
    img_ids = FluxPipeline._prepare_latent_image_ids(
        1, height_lat // 2, width_lat // 2, device, torch.float16
    )
    txt_ids = torch.zeros(prompt_embeds.shape[1], 3, device=device, dtype=torch.float16)

    import numpy as np

    sigmas = np.linspace(1.0, 1.0 / STEPS, STEPS).tolist()
    mu = calculate_shift(
        latents.shape[1],
        scheduler.config.get("base_image_seq_len", 256),
        scheduler.config.get("max_image_seq_len", 4096),
        scheduler.config.get("base_shift", 0.5),
        scheduler.config.get("max_shift", 1.15),
    )
    timesteps, _ = retrieve_timesteps(scheduler, STEPS, device, sigmas=sigmas, mu=mu)

    # Schnell: guidance_embeds may exist on transformer config
    guidance = None
    if getattr(transformer.config, "guidance_embeds", False):
        guidance = torch.full((latents.shape[0],), 0.0, device=device, dtype=torch.float32)

    with torch.inference_mode():
        for i, t in enumerate(timesteps):
            timestep = t.expand(latents.shape[0]).to(latents.dtype)
            noise_pred = transformer(
                hidden_states=latents,
                timestep=timestep / 1000,
                guidance=guidance,
                pooled_projections=pooled,
                encoder_hidden_states=prompt_embeds,
                txt_ids=txt_ids,
                img_ids=img_ids,
                return_dict=False,
            )[0]
            latents = scheduler.step(noise_pred, t, latents, return_dict=False)[0]
            logger.info(
                "DENOISE step %s/%s free_vram=%.2fGB",
                i + 1,
                STEPS,
                torch.cuda.mem_get_info()[0] / 1024**3,
            )

    torch.save({"latents": latents.cpu(), "height": HEIGHT, "width": WIDTH}, LATENTS_PATH)
    logger.info("DENOISE: saved %s", LATENTS_PATH)


def phase_decode() -> None:
    import torch
    from diffusers import AutoencoderKL
    from diffusers.image_processor import VaeImageProcessor

    from ai.sketch_processor import apply_pencil_sketch

    data = torch.load(LATENTS_PATH, map_location="cpu", weights_only=False)
    latents = data["latents"]
    height, width = data["height"], data["width"]
    _free()

    logger.info("DECODE: loading VAE on CUDA")
    vae = AutoencoderKL.from_pretrained(
        str(LOCAL), subfolder="vae", torch_dtype=torch.float16, low_cpu_mem_usage=True
    ).to("cuda").eval()
    try:
        vae.enable_slicing()
        vae.enable_tiling()
    except Exception:
        pass

    from diffusers.pipelines.flux.pipeline_flux import FluxPipeline

    latents = FluxPipeline._unpack_latents(latents, height, width, vae_scale_factor=8)
    scaling = getattr(vae.config, "scaling_factor", 0.3611)
    shift = getattr(vae.config, "shift_factor", 0.1159)
    latents = (latents.to("cuda", dtype=torch.float16) / scaling) + shift

    with torch.inference_mode():
        image = vae.decode(latents, return_dict=False)[0]
    image = VaeImageProcessor(vae_scale_factor=8).postprocess(image, output_type="pil")[0]

    sketch = apply_pencil_sketch(image)
    out_dir = ROOT / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"flux_full_prompt_sketch_{SEED}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    sketch.save(path)
    logger.info("DECODE: saved %s", path)
    print(path)


def main() -> int:
    phase = (sys.argv[1] if len(sys.argv) > 1 else "all").lower()
    if phase == "encode":
        phase_encode()
    elif phase == "denoise":
        phase_denoise()
    elif phase == "decode":
        phase_decode()
    elif phase == "all":
        import subprocess

        py = sys.executable
        for step in ("encode", "denoise", "decode"):
            logger.info("=== running phase %s in subprocess ===", step)
            r = subprocess.run([py, str(Path(__file__)), step], cwd=str(ROOT))
            if r.returncode != 0:
                return r.returncode
    else:
        raise SystemExit(f"Unknown phase: {phase}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
