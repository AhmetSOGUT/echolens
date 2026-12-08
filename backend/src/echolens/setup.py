"""`echolens setup`: detects the hardware, recommends a Hardware Profile and writes the
chosen profile's settings to the config file (`.env`)."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from echolens.config import Settings
from echolens.config_file import read_config_file, update_config_file
from echolens.hardware import HardwareFacts
from echolens.models import ModelDownloader, ModelDownloadError, required_models
from echolens.profiles import PROFILES, HardwareProfile, recommend


@dataclass(frozen=True)
class ApiKey:
    """A free-tier API key a provider needs."""

    label: str
    variable: str
    url: str  # where to get one
    may_train: bool  # the free tier may use what it is sent for training


API_KEYS = {
    # Groq's terms say it doesn't train on what it is sent; Gemini's free tier and the hosts
    # of OpenRouter's free models may.
    "groq": ApiKey("Groq", "ECHOLENS_GROQ_API_KEY", "https://console.groq.com/keys", False),
    "gemini": ApiKey(
        "Gemini", "ECHOLENS_GEMINI_API_KEY", "https://aistudio.google.com/apikey", True
    ),
    "openrouter": ApiKey(
        "OpenRouter", "ECHOLENS_OPENROUTER_API_KEY", "https://openrouter.ai/keys", True
    ),
}


class Console(Protocol):
    def ask(self, prompt: str) -> str: ...
    def say(self, text: str) -> None: ...


def run_setup(
    facts: HardwareFacts,
    console: Console,
    *,
    env_file: Path,
    downloader: ModelDownloader,
    profile: str | None = None,
    download: bool = True,
) -> HardwareProfile:
    """Set EchoLens up for this machine. `profile` (from the command line) skips the question
    which profile to use; it must name one of PROFILES. `download`: download the profile's
    models now, rather than on first use."""
    recommended, reason = recommend(facts)
    console.say(f"Recommended Hardware Profile: {recommended.name}")
    console.say(reason)
    chosen = PROFILES[profile] if profile else _choose_profile(console, recommended)
    _warn_if_beyond_hardware(console, chosen, facts)
    _warn_about_training(console, chosen)
    config = read_config_file(env_file)
    _warn_about_embedder_switch(console, chosen, config)
    keys = _ask_for_keys(console, chosen, config)
    update_config_file(env_file, _config_values(chosen) | keys)
    console.say(f"Wrote the {chosen.name} profile's settings to {env_file}.")
    # The profile's own settings win over the environment: its models, not a shell's.
    settings = Settings.from_file(env_file, **chosen.settings)
    download_models(settings, console, downloader, download=download)
    return chosen


def download_models(
    settings: Settings, console: Console, downloader: ModelDownloader, *, download: bool = True
) -> bool:
    """Download the configured providers' local models; whether all of them arrived. A model
    that fails is reported and the rest are still downloaded."""
    models = required_models(settings)
    if not models:
        console.say("This configuration uses no local models: nothing to download.")
        return True
    if not download:
        console.say(
            "Models to download: " + ", ".join(str(m) for m in models) + ". They download on "
            "first use, or now with `echolens download-models`."
        )
        return True
    all_arrived = True
    for model in models:
        console.say(f"Downloading {model}...")
        try:
            downloader.download(model)
        except ModelDownloadError as exc:
            console.say(f"Could not download {model}: {exc}")
            all_arrived = False
    return all_arrived


def _choose_profile(console: Console, recommended: HardwareProfile) -> HardwareProfile:
    console.say("\nHardware Profiles:")
    for p in PROFILES.values():
        console.say(f"  {p.name}: {p.summary}")
    while True:
        answer = console.ask(f"Profile [{recommended.name}]: ").strip()
        if not answer:
            return recommended
        if answer in PROFILES:
            return PROFILES[answer]
        console.say(f"{answer} is not a Hardware Profile. Choose one of {', '.join(PROFILES)}.")


def _warn_if_beyond_hardware(
    console: Console, profile: HardwareProfile, facts: HardwareFacts
) -> None:
    gpu = facts.largest_gpu
    vram = gpu.vram_gb if gpu else 0
    if profile.gpu and vram < profile.min_vram_gb:
        console.say(
            f"Warning: {profile.name} expects an NVIDIA GPU with "
            f"{round(profile.min_vram_gb):g} GB of VRAM; "
            + (f"your {gpu.name} has {vram:g} GB." if gpu else "none was found.")
            + " Transcription may fail or run out of memory."
        )


def _capabilities(profile: HardwareProfile) -> dict[str, list[str]]:
    """What the profile's providers do (as "nothing can …" says it), and which serve it."""
    settings = profile.settings
    embedder = settings.get("embedder", "local")
    return {
        "transcribe": _names(settings.get("transcription_chain")),
        "index or search": ["gemini" if embedder == "gemini" else "local"],
        "answer questions": _names(settings.get("generation_chain")),
    }


def _names(chain: object) -> list[str]:
    return [str(name) for name in chain] if isinstance(chain, list) else []


def _keyed_providers(profile: HardwareProfile) -> list[str]:
    """The profile's providers that need an API key, in API_KEYS' order."""
    used = {p for providers in _capabilities(profile).values() for p in providers}
    return [provider for provider in API_KEYS if provider in used]


def _warn_about_embedder_switch(
    console: Console, profile: HardwareProfile, config: dict[str, str]
) -> None:
    """Each embedder has its own vector space (ADR 0003): what was indexed with one can't be
    searched with another."""
    before = config.get("ECHOLENS_EMBEDDER", "local")
    after = str(profile.settings.get("embedder", "local"))
    if before != after:
        console.say(
            f"Warning: this switches embeddings from {before} to {after}. Sources already "
            "indexed can't be searched with it until `echolens reindex` re-embeds them (in "
            "Docker: `docker compose run --rm worker echolens reindex`)."
        )


def _warn_about_training(console: Console, profile: HardwareProfile) -> None:
    labels = [API_KEYS[p].label for p in _keyed_providers(profile) if API_KEYS[p].may_train]
    if labels:
        console.say(
            f"Privacy: this profile can send transcripts and questions to the free tiers of "
            f"{' and '.join(labels)}, which may use what you send them for training. For "
            "private recordings, skip their keys or choose a local profile."
        )


def _ask_for_keys(
    console: Console, profile: HardwareProfile, config: dict[str, str]
) -> dict[str, str]:
    """Ask for the profile's API keys; the ones given. Enter skips a key, or keeps the one
    already in the config file. Flags capabilities nothing can serve without a key."""
    capabilities = _capabilities(profile)
    given: dict[str, str] = {}
    for provider in _keyed_providers(profile):
        key = API_KEYS[provider]
        uses = " and ".join(
            verb for verb, providers in capabilities.items() if provider in providers
        )
        already = " [already set, Enter keeps it]" if config.get(key.variable) else ""
        console.say(f"{key.label} is used to {uses}. Get a free key at {key.url}")
        if answer := console.ask(f"{key.label} API key{already}: ").strip():
            given[key.variable] = answer
    have = {
        p for p in API_KEYS if given.get(API_KEYS[p].variable) or config.get(API_KEYS[p].variable)
    }
    for verb, providers in capabilities.items():
        if providers and all(p in API_KEYS and p not in have for p in providers):
            missing = " or ".join(API_KEYS[p].variable for p in providers)
            console.say(
                f"Warning: Without {missing}, nothing can {verb}. Add it to the config file."
            )
    return given


def _config_values(profile: HardwareProfile) -> dict[str, str]:
    """The profile's settings as config file lines' names and values."""
    values = {"ECHOLENS_HARDWARE_PROFILE": profile.name}
    for name, value in profile.settings.items():
        rendered = ",".join(value) if isinstance(value, list) else str(value)
        values[f"ECHOLENS_{name.upper()}"] = rendered
    compose_files = ["docker-compose.yml"] + (["docker-compose.gpu.yml"] if profile.gpu else [])
    # Docker Compose separates COMPOSE_FILE's files with the OS's path separator.
    values["COMPOSE_FILE"] = os.pathsep.join(compose_files)
    return values
