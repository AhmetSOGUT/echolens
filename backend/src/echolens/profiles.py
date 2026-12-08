"""Hardware Profiles: which providers and models EchoLens uses, chosen for what a machine can
run. `echolens setup` recommends one from the machine's hardware and writes its settings to
the config file, where they stay editable."""

from dataclasses import dataclass, field

from echolens.hardware import HardwareFacts

_FREE_APIS_FOR_ANSWERS = ["groq", "gemini", "openrouter"]


@dataclass(frozen=True)
class HardwareProfile:
    name: str
    summary: str
    # Settings (as `Settings` names them) the profile sets; the rest keep their defaults.
    settings: dict[str, object] = field(default_factory=dict)
    gpu: bool = False  # transcribes on an NVIDIA GPU (Docker: docker-compose.gpu.yml)
    min_vram_gb: float = 0


CLOUD_FREE = HardwareProfile(
    "cloud-free",
    "Everything via free API tiers: Groq transcribes, Gemini embeds, Groq, Gemini and "
    "OpenRouter answer; no reranking. Nothing to download; needs Groq and Gemini keys.",
    {
        "transcription_chain": ["groq"],
        "embedder": "gemini",
        "reranker": "none",
        "generation_chain": _FREE_APIS_FOR_ANSWERS,
    },
)
CPU_LITE = HardwareProfile(
    "cpu-lite",
    "Small local models on the CPU (Whisper small, bge-m3 embeddings and reranker), free "
    "APIs for answers. Downloads about 3.3 GB.",
    {
        "transcription_chain": ["faster-whisper"],
        "faster_whisper_model": "small",
        "faster_whisper_device": "cpu",
        "faster_whisper_compute_type": "int8",
        "embedder": "local",
        "reranker": "local",
        "generation_chain": _FREE_APIS_FOR_ANSWERS,
    },
)
GPU_4GB = HardwareProfile(
    "gpu-4gb",
    "Groq Whisper first, local Whisper large-v3-turbo on the GPU when Groq's daily limit is "
    "reached; local bge-m3 embeddings and reranker; free APIs for answers. Downloads about "
    "4.6 GB.",
    {
        "transcription_chain": ["groq", "faster-whisper"],
        "faster_whisper_model": "large-v3-turbo",
        "faster_whisper_device": "cuda",
        "faster_whisper_compute_type": "int8_float16",
        "embedder": "local",
        "reranker": "local",
        "generation_chain": _FREE_APIS_FOR_ANSWERS,
    },
    gpu=True,
    min_vram_gb=3.5,
)
GPU_8GB = HardwareProfile(
    "gpu-8gb+",
    "Fully local and offline: Whisper large-v3 on the GPU, bge-m3 embeddings and reranker, "
    "answers from "
    "Qwen 2.5 7B via Ollama (install it from https://ollama.com). Free APIs can be added to "
    "ECHOLENS_GENERATION_CHAIN as a fallback. Downloads about 10.6 GB.",
    {
        "transcription_chain": ["faster-whisper"],
        "faster_whisper_model": "large-v3",
        "faster_whisper_device": "cuda",
        "faster_whisper_compute_type": "float16",
        "embedder": "local",
        "reranker": "local",
        "generation_chain": ["ollama"],
        "ollama_model": "qwen2.5:7b",
    },
    gpu=True,
    min_vram_gb=7.5,
)
PROFILES = {p.name: p for p in (CLOUD_FREE, CPU_LITE, GPU_4GB, GPU_8GB)}

MIN_RAM_GB = 7.5  # "8 GB" machines report a little less; bge-m3 needs ~3 GB of it
MIN_CPU_CORES = 4


def recommend(facts: HardwareFacts) -> tuple[HardwareProfile, str]:
    """The profile this machine runs best, and why."""
    gpu = facts.largest_gpu
    if facts.ram_gb < MIN_RAM_GB:
        return CLOUD_FREE, (
            f"{facts.ram_gb:g} GB of RAM is too little to run local models alongside "
            "EchoLens (8 GB is needed), so free API tiers do the work."
        )
    if gpu and gpu.vram_gb >= GPU_8GB.min_vram_gb:
        return GPU_8GB, (
            f"Your {gpu.name} has {gpu.vram_gb:g} GB of VRAM: enough to run every model "
            "locally, so your content never leaves this machine."
        )
    if gpu and gpu.vram_gb >= GPU_4GB.min_vram_gb:
        return GPU_4GB, (
            f"Your {gpu.name} has {gpu.vram_gb:g} GB of VRAM: enough for local Whisper on the "
            "GPU, not for a local answer model, so free APIs answer."
        )
    if facts.cpu_cores >= MIN_CPU_CORES:
        return CPU_LITE, (
            f"No NVIDIA GPU with 4 GB of VRAM was found, but {facts.cpu_cores} CPU cores and "
            f"{facts.ram_gb:g} GB of RAM run small local models; free APIs answer."
        )
    return CLOUD_FREE, (
        f"No NVIDIA GPU was found and {facts.cpu_cores} CPU cores would transcribe slowly, "
        "so free API tiers do the work."
    )
