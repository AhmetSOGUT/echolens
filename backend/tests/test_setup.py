"""`echolens setup`: hardware facts are injected, and the tests assert the recommended Hardware
Profile, the provider chains written to the config file, the API keys asked for and the
models scheduled for download. No real GPU is needed."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from echolens.hardware import GpuFacts, HardwareFacts
from echolens.models import ModelDownload, ModelDownloadError
from echolens.setup import run_setup

GTX_1650_LAPTOP = HardwareFacts(
    gpus=(GpuFacts("NVIDIA GeForce GTX 1650", vram_gb=4.0),),
    ram_gb=16,
    cpu_cores=8,
    cpu_name="Intel Core i5-10300H",
)
RTX_4070_DESKTOP = HardwareFacts(
    gpus=(GpuFacts("NVIDIA GeForce RTX 4070", vram_gb=12.0),),
    ram_gb=32,
    cpu_cores=16,
    cpu_name="AMD Ryzen 7 7700X",
)
OFFICE_LAPTOP = HardwareFacts(gpus=(), ram_gb=16, cpu_cores=8, cpu_name="Intel Core i7-1165G7")
OLD_NETBOOK = HardwareFacts(gpus=(), ram_gb=4, cpu_cores=2, cpu_name="Intel Celeron N4020")
GPU_WITH_LITTLE_RAM = HardwareFacts(
    gpus=(GpuFacts("NVIDIA GeForce GTX 1050 Ti", vram_gb=4.0),),
    ram_gb=4,
    cpu_cores=4,
    cpu_name="Intel Core i5-7300HQ",
)


class FakeConsole:
    """Answers setup's questions from a script, in order; Enter (the default) once it runs
    out. Records everything setup says."""

    def __init__(self, answers: Sequence[str] = ()) -> None:
        self._answers = list(answers)
        self.prompts: list[str] = []
        self.said: list[str] = []

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self._answers.pop(0) if self._answers else ""

    def say(self, text: str) -> None:
        self.said.append(text)

    @property
    def output(self) -> str:
        return "\n".join(self.said + self.prompts)


class FakeDownloader:
    def __init__(self) -> None:
        self.downloaded: list[ModelDownload] = []

    def download(self, model: ModelDownload) -> None:
        self.downloaded.append(model)


def _config(env_file: Path) -> dict[str, str]:
    values = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            name, _, value = line.partition("=")
            values[name] = value
    return values


def _setup(
    facts: HardwareFacts,
    env_file: Path,
    answers: Sequence[str] = (),
    *,
    profile: str | None = None,
) -> tuple[FakeConsole, FakeDownloader]:
    console, downloader = FakeConsole(answers), FakeDownloader()
    run_setup(facts, console, env_file=env_file, downloader=downloader, profile=profile)
    return console, downloader


@pytest.mark.parametrize(
    ("facts", "profile"),
    [
        (RTX_4070_DESKTOP, "gpu-8gb+"),
        (GTX_1650_LAPTOP, "gpu-4gb"),
        (OFFICE_LAPTOP, "cpu-lite"),
        (OLD_NETBOOK, "cloud-free"),
        (GPU_WITH_LITTLE_RAM, "cloud-free"),
    ],
)
def test_the_hardware_decides_the_recommended_profile(
    facts: HardwareFacts, profile: str, tmp_path: Path
) -> None:
    console, _ = _setup(facts, tmp_path / ".env")

    assert f"Recommended Hardware Profile: {profile}" in console.output
    assert _config(tmp_path / ".env")["ECHOLENS_HARDWARE_PROFILE"] == profile


def test_enter_accepts_the_recommended_profile_and_writes_its_provider_chains(
    tmp_path: Path,
) -> None:
    _setup(GTX_1650_LAPTOP, tmp_path / ".env")

    config = _config(tmp_path / ".env")
    assert config["ECHOLENS_HARDWARE_PROFILE"] == "gpu-4gb"
    assert config["ECHOLENS_TRANSCRIPTION_CHAIN"] == "groq,faster-whisper"
    assert config["ECHOLENS_GENERATION_CHAIN"] == "groq,gemini,openrouter"
    assert config["ECHOLENS_EMBEDDER"] == "local"
    assert config["ECHOLENS_FASTER_WHISPER_MODEL"] == "large-v3-turbo"
    assert config["ECHOLENS_FASTER_WHISPER_DEVICE"] == "cuda"


@pytest.mark.parametrize(
    ("profile", "transcription", "embedder", "reranker", "generation"),
    [
        ("cloud-free", "groq", "gemini", "none", "groq,gemini,openrouter"),
        ("cpu-lite", "faster-whisper", "local", "local", "groq,gemini,openrouter"),
        ("gpu-4gb", "groq,faster-whisper", "local", "local", "groq,gemini,openrouter"),
        ("gpu-8gb+", "faster-whisper", "local", "local", "ollama"),
    ],
)
def test_each_profile_writes_its_provider_chains(
    profile: str,
    transcription: str,
    embedder: str,
    reranker: str,
    generation: str,
    tmp_path: Path,
) -> None:
    _setup(RTX_4070_DESKTOP, tmp_path / ".env", [profile])

    config = _config(tmp_path / ".env")
    assert config["ECHOLENS_TRANSCRIPTION_CHAIN"] == transcription
    assert config["ECHOLENS_EMBEDDER"] == embedder
    assert config["ECHOLENS_RERANKER"] == reranker
    assert config["ECHOLENS_GENERATION_CHAIN"] == generation


def test_the_user_can_override_the_recommended_profile(tmp_path: Path) -> None:
    console, _ = _setup(GTX_1650_LAPTOP, tmp_path / ".env", ["cloud-free"])

    config = _config(tmp_path / ".env")
    assert config["ECHOLENS_HARDWARE_PROFILE"] == "cloud-free"
    assert config["ECHOLENS_TRANSCRIPTION_CHAIN"] == "groq"
    assert config["ECHOLENS_EMBEDDER"] == "gemini"
    for name in ("cloud-free", "cpu-lite", "gpu-4gb", "gpu-8gb+"):
        assert name in console.output  # every profile is offered


def test_a_profile_given_on_the_command_line_is_used_without_asking(tmp_path: Path) -> None:
    console, _ = _setup(OFFICE_LAPTOP, tmp_path / ".env", profile="cloud-free")

    assert _config(tmp_path / ".env")["ECHOLENS_HARDWARE_PROFILE"] == "cloud-free"
    assert not any("Profile" in prompt for prompt in console.prompts)


def test_an_unknown_profile_is_asked_again(tmp_path: Path) -> None:
    console, _ = _setup(OFFICE_LAPTOP, tmp_path / ".env", ["gpu-16gb", "cpu-lite"])

    assert "gpu-16gb is not a Hardware Profile" in console.output
    assert _config(tmp_path / ".env")["ECHOLENS_HARDWARE_PROFILE"] == "cpu-lite"


def test_choosing_a_profile_the_hardware_cannot_run_warns(tmp_path: Path) -> None:
    console, _ = _setup(GTX_1650_LAPTOP, tmp_path / ".env", ["gpu-8gb+"])

    assert "gpu-8gb+ expects an NVIDIA GPU with 8 GB of VRAM" in console.output


def test_gpu_profiles_switch_docker_compose_to_the_gpu_worker(tmp_path: Path) -> None:
    _setup(GTX_1650_LAPTOP, tmp_path / ".env")
    assert "docker-compose.gpu.yml" in _config(tmp_path / ".env")["COMPOSE_FILE"]

    _setup(GTX_1650_LAPTOP, tmp_path / ".env", ["cpu-lite"])
    assert "docker-compose.gpu.yml" not in _config(tmp_path / ".env")["COMPOSE_FILE"]


def test_setup_keeps_the_config_file_s_other_settings_and_comments(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Host port for PostgreSQL\nECHOLENS_POSTGRES_HOST_PORT=5433\n"
        "ECHOLENS_TRANSCRIPTION_CHAIN=faster-whisper\n",
        encoding="utf-8",
    )

    _setup(OLD_NETBOOK, env_file)

    text = env_file.read_text(encoding="utf-8")
    assert "# Host port for PostgreSQL\nECHOLENS_POSTGRES_HOST_PORT=5433\n" in text
    assert text.count("ECHOLENS_TRANSCRIPTION_CHAIN=") == 1
    assert _config(env_file)["ECHOLENS_TRANSCRIPTION_CHAIN"] == "groq"


@pytest.mark.parametrize(
    ("profile", "downloads"),
    [
        ("cloud-free", []),
        (
            "cpu-lite",
            [
                ModelDownload("whisper", "small"),
                ModelDownload("embedding", "BAAI/bge-m3"),
                ModelDownload("reranker", "BAAI/bge-reranker-v2-m3-int8"),
            ],
        ),
        (
            "gpu-4gb",
            [
                ModelDownload("whisper", "large-v3-turbo"),
                ModelDownload("embedding", "BAAI/bge-m3"),
                ModelDownload("reranker", "BAAI/bge-reranker-v2-m3-int8"),
            ],
        ),
        (
            "gpu-8gb+",
            [
                ModelDownload("whisper", "large-v3"),
                ModelDownload("embedding", "BAAI/bge-m3"),
                ModelDownload("reranker", "BAAI/bge-reranker-v2-m3-int8"),
                ModelDownload("ollama", "qwen2.5:7b"),
            ],
        ),
    ],
)
def test_only_the_chosen_profile_s_models_are_downloaded(
    profile: str, downloads: list[ModelDownload], tmp_path: Path
) -> None:
    _, downloader = _setup(RTX_4070_DESKTOP, tmp_path / ".env", [profile])

    assert downloader.downloaded == downloads


def test_the_shell_s_settings_do_not_change_the_profile_s_download_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ECHOLENS_TRANSCRIPTION_CHAIN", "groq")
    monkeypatch.setenv("ECHOLENS_EMBEDDER", "gemini")

    _, downloader = _setup(OFFICE_LAPTOP, tmp_path / ".env", ["cpu-lite"])

    assert downloader.downloaded == [
        ModelDownload("whisper", "small"),
        ModelDownload("embedding", "BAAI/bge-m3"),
        ModelDownload("reranker", "BAAI/bge-reranker-v2-m3-int8"),
    ]


def test_models_can_be_left_for_later(tmp_path: Path) -> None:
    console, downloader = FakeConsole(), FakeDownloader()

    run_setup(
        GTX_1650_LAPTOP,
        console,
        env_file=tmp_path / ".env",
        downloader=downloader,
        download=False,
    )

    assert downloader.downloaded == []
    assert "echolens download-models" in console.output


def test_a_failed_download_is_reported_and_the_rest_continue(tmp_path: Path) -> None:
    class FailingWhisper(FakeDownloader):
        def download(self, model: ModelDownload) -> None:
            if model.kind == "whisper":
                raise ModelDownloadError("faster-whisper is not installed.")
            super().download(model)

    console, downloader = FakeConsole(["cpu-lite"]), FailingWhisper()
    run_setup(OFFICE_LAPTOP, console, env_file=tmp_path / ".env", downloader=downloader)

    assert downloader.downloaded == [
        ModelDownload("embedding", "BAAI/bge-m3"),
        ModelDownload("reranker", "BAAI/bge-reranker-v2-m3-int8"),
    ]
    assert "faster-whisper is not installed." in console.output
    assert _config(tmp_path / ".env")["ECHOLENS_HARDWARE_PROFILE"] == "cpu-lite"


def _key_prompts(console: FakeConsole) -> list[str]:
    return [prompt for prompt in console.prompts if "API key" in prompt]


def test_a_fully_local_profile_asks_for_no_api_keys(tmp_path: Path) -> None:
    console, _ = _setup(RTX_4070_DESKTOP, tmp_path / ".env")

    assert _key_prompts(console) == []


def test_only_the_keys_the_profile_needs_are_asked_for_with_where_to_get_them(
    tmp_path: Path,
) -> None:
    console, _ = _setup(
        OLD_NETBOOK, tmp_path / ".env", ["", "groq-key", "gemini-key", "openrouter-key"]
    )

    prompts = _key_prompts(console)
    assert len(prompts) == 3
    assert "Groq" in prompts[0] and "https://console.groq.com/keys" in console.output
    assert "Gemini" in prompts[1] and "https://aistudio.google.com/apikey" in console.output
    assert "OpenRouter" in prompts[2] and "https://openrouter.ai/keys" in console.output
    config = _config(tmp_path / ".env")
    assert config["ECHOLENS_GROQ_API_KEY"] == "groq-key"
    assert config["ECHOLENS_GEMINI_API_KEY"] == "gemini-key"
    assert config["ECHOLENS_OPENROUTER_API_KEY"] == "openrouter-key"


def test_a_key_already_in_the_config_file_is_kept_on_enter(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ECHOLENS_GEMINI_API_KEY=existing-key\n", encoding="utf-8")

    console, _ = _setup(OLD_NETBOOK, env_file, ["", "groq-key", ""])

    assert "already set" in _key_prompts(console)[1]
    assert _config(env_file)["ECHOLENS_GEMINI_API_KEY"] == "existing-key"
    assert "existing-key" not in console.output  # keys are never echoed


def test_a_skipped_key_the_profile_cannot_do_without_is_flagged(tmp_path: Path) -> None:
    console, _ = _setup(OLD_NETBOOK, tmp_path / ".env", ["", "", "gemini-key", ""])

    assert "Without ECHOLENS_GROQ_API_KEY, nothing can transcribe" in console.output
    assert "ECHOLENS_GROQ_API_KEY" not in _config(tmp_path / ".env")


def test_skipping_every_answer_provider_s_key_is_flagged(tmp_path: Path) -> None:
    console, _ = _setup(OFFICE_LAPTOP, tmp_path / ".env", ["", "", "", ""])

    assert "nothing can answer questions" in console.output


@pytest.mark.parametrize("profile", ["cloud-free", "cpu-lite", "gpu-4gb"])
def test_profiles_using_free_tiers_that_may_train_on_data_warn(
    profile: str, tmp_path: Path
) -> None:
    console, _ = _setup(RTX_4070_DESKTOP, tmp_path / ".env", [profile])

    assert "may use what you send them for training" in console.output
    assert "Gemini" in console.output and "OpenRouter" in console.output


def test_a_fully_local_profile_shows_no_privacy_warning(tmp_path: Path) -> None:
    console, _ = _setup(RTX_4070_DESKTOP, tmp_path / ".env")

    assert "training" not in console.output


def test_a_profile_that_switches_the_embedder_warns_that_sources_need_reindexing(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("ECHOLENS_EMBEDDER=local\n", encoding="utf-8")

    console, _ = _setup(OLD_NETBOOK, env_file)

    assert "echolens reindex" in console.output


def test_a_profile_that_keeps_the_embedder_does_not_warn_about_reindexing(
    tmp_path: Path,
) -> None:
    console, _ = _setup(GTX_1650_LAPTOP, tmp_path / ".env")

    assert "reindex" not in console.output
