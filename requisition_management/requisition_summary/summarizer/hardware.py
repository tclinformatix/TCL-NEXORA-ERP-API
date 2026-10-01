import os
from dataclasses import dataclass, asdict

from django.core.cache import cache

PLACEMENT_CACHE_KEY = "requisition_summarizer_placement_{model}_{device}"
PLACEMENT_CACHE_TTL = 600

# Parallel prompts only pay off while the weights sit fully in VRAM. With any layers
# on the CPU the requests fight over the same cores and every one of them slows down.
GPU_MAX_CONCURRENCY = 3
CPU_MAX_CONCURRENCY = 2
GPU_CHUNK_SIZE = 6
CPU_CHUNK_SIZE = 12
# End-to-end per item including validation retries, measured on llama3.2:3b with an
# RTX 3060 (15 items, 3 in parallel: 11.8s) and a Ryzen 7 5700X (15 items, 2 in parallel: 71s).
SECONDS_PER_ITEM = {"gpu": 2.2, "hybrid": 5.0, "cpu": 9.5, "configured": 9.5, "hosted": 0.35}
# A hosted model has no cores to fight over: the limit is the provider's rate limit, and
# a day's top sheet is a few dozen calls. Chunks are large because the instructions and
# examples (~1,500 tokens) are paid for once per call.
HOSTED_MAX_CONCURRENCY = 6
HOSTED_CHUNK_SIZE = 20


def chunk_size_for(placement, configured="auto"):
    if str(configured).strip().lower() != "auto":
        try:
            return max(1, int(configured))
        except (TypeError, ValueError):
            pass
    if placement.mode == "hosted":
        return HOSTED_CHUNK_SIZE
    return GPU_CHUNK_SIZE if placement.mode == "gpu" else CPU_CHUNK_SIZE


def estimated_seconds(items, mode="cpu"):
    return items * SECONDS_PER_ITEM.get(mode, SECONDS_PER_ITEM["cpu"])


@dataclass
class Placement:
    mode: str          # gpu | hybrid | cpu | configured | hosted
    concurrency: int
    vram_share: float  # 0..1 of the model held in VRAM

    def as_dict(self):
        return asdict(self)


def _classify(models, model_name):
    for entry in models:
        if entry.get("name") in (model_name, f"{model_name}:latest") or entry.get("model") == model_name:
            size = entry.get("size") or 0
            vram = entry.get("size_vram") or 0
            share = (vram / size) if size else 0.0
            if share >= 0.99:
                return "gpu", share
            if share > 0:
                return "hybrid", share
            return "cpu", 0.0
    return "cpu", 0.0


def detect_placement(client, configured="auto"):
    if getattr(client, "hosted", False):
        try:
            concurrency = max(1, int(configured))
        except (TypeError, ValueError):
            concurrency = HOSTED_MAX_CONCURRENCY
        return Placement(mode="hosted", concurrency=concurrency, vram_share=0.0)

    if str(configured).strip().lower() != "auto":
        try:
            return Placement(mode="configured", concurrency=max(1, int(configured)), vram_share=0.0)
        except (TypeError, ValueError):
            pass

    key = PLACEMENT_CACHE_KEY.format(model=client.model, device="cpu" if getattr(client, "cpu_only", False) else "auto")
    cached = cache.get(key)
    if cached:
        return Placement(**cached)

    client.ensure_loaded()
    mode, share = _classify(client.running_models(), client.model)
    if mode == "gpu":
        concurrency = GPU_MAX_CONCURRENCY
    elif mode == "hybrid":
        concurrency = 1
    else:
        concurrency = max(1, min(CPU_MAX_CONCURRENCY, (os.cpu_count() or 1) // 8))
    placement = Placement(mode=mode, concurrency=concurrency, vram_share=round(share, 2))
    cache.set(key, placement.as_dict(), PLACEMENT_CACHE_TTL)
    return placement
