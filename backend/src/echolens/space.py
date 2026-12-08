"""Deploying the public demo's backend to a Hugging Face Space (#22, ADR 0009).

A deployment uploads the backend's code, the Space's own files (`deploy/space/`: its
Dockerfile, README and start script) and the demo archive's bundle, then the Space builds
and runs them. The provider keys become the Space's secrets and the embedder that built the
bundle its variables, so the Space searches the bundle's vectors with their own model."""

import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from echolens.archive import ArchiveImportError, bundle_embedding_model
from echolens.config import Settings
from echolens.embedders import embedding_model_name, embedding_model_setting

BACKEND_DIR = Path(__file__).resolve().parents[2]
SPACE_FILES_DIR = BACKEND_DIR.parent / "deploy" / "space"
BUNDLE_NAME = "demo.jsonl.gz"


class SpaceDeployError(Exception):
    """The demo can't be deployed as asked. The message says why."""


class SpaceHost(Protocol):
    """Where Spaces live: Hugging Face, or a fake in tests."""

    def create_space(self, space_id: str) -> None:
        """Create a public Docker Space, unless it exists."""

    def set_secret(self, space_id: str, key: str, value: str) -> None: ...

    def set_variable(self, space_id: str, key: str, value: str) -> None: ...

    def upload_folder(self, space_id: str, folder: Path) -> None:
        """Make the Space's files exactly the folder's, which rebuilds it."""


class HuggingFaceSpaces:
    """Spaces on huggingface.co, with the token in `HF_TOKEN` (or a `hf auth login`)."""

    def __init__(self, token: str | None = None) -> None:
        from huggingface_hub import HfApi

        self._api = HfApi(token=token)

    def create_space(self, space_id: str) -> None:
        with _refused():
            self._api.create_repo(space_id, repo_type="space", space_sdk="docker", exist_ok=True)

    def set_secret(self, space_id: str, key: str, value: str) -> None:
        with _refused():
            self._api.add_space_secret(space_id, key, value)

    def set_variable(self, space_id: str, key: str, value: str) -> None:
        with _refused():
            self._api.add_space_variable(space_id, key, value)

    def upload_folder(self, space_id: str, folder: Path) -> None:
        # Deleting what isn't uploaded drops files an earlier deployment had; Hugging Face
        # keeps .gitattributes, which routes the bundle to its large-file storage.
        with _refused():
            self._api.upload_folder(
                repo_id=space_id,
                repo_type="space",
                folder_path=folder,
                delete_patterns="*",
                commit_message="Deploy EchoLens",
            )


@contextmanager
def _refused() -> Iterator[None]:
    """Hugging Face's refusals (a missing or read-only token, a name taken) as ours."""
    from huggingface_hub.errors import HfHubHTTPError

    try:
        yield
    except HfHubHTTPError as exc:
        raise SpaceDeployError(f"Hugging Face refused: {exc}") from exc


# The settings whose values become the Space's secrets: the answering providers' keys.
_PROVIDER_KEYS = ("groq_api_key", "gemini_api_key", "openrouter_api_key")


def _env_name(setting: str) -> str:
    """The environment variable a setting is read from."""
    return f"{Settings.model_config.get('env_prefix', '')}{setting}".upper()


def deploy_space(host: SpaceHost, space_id: str, *, settings: Settings, bundle: Path) -> None:
    """Deploy the demo to `space_id`: the backend with the `bundle` it starts from, the keys
    `settings` has as secrets. `settings` must embed with the bundle's model."""
    try:
        bundle_model = bundle_embedding_model(bundle)
    except ArchiveImportError as exc:
        raise SpaceDeployError(str(exc)) from exc
    model = embedding_model_name(settings)
    if bundle_model != model:
        raise SpaceDeployError(
            f"The bundle's vectors come from {bundle_model}, but this configuration embeds "
            f"with {model}: deploy with the configuration that built the bundle."
        )
    secrets = {
        _env_name(setting): value
        for setting in _PROVIDER_KEYS
        if (value := getattr(settings, setting))
    }
    if not secrets:
        raise SpaceDeployError(
            "No provider key is configured (Groq, Gemini or OpenRouter), so the demo "
            "couldn't answer: add one to .env first."
        )
    if settings.embedder == "gemini" and not settings.gemini_api_key:
        raise SpaceDeployError(
            "The bundle is searched with Gemini embeddings, but no Gemini key is "
            "configured: add ECHOLENS_GEMINI_API_KEY to .env first."
        )
    variables = {
        _env_name("embedder"): settings.embedder,
        _env_name(embedding_model_setting(settings)): model,
    }
    if settings.example_questions:
        variables[_env_name("example_questions")] = json.dumps(
            settings.example_questions, ensure_ascii=False
        )
    host.create_space(space_id)
    for name, value in secrets.items():
        host.set_secret(space_id, name, value)
    for name, value in variables.items():
        host.set_variable(space_id, name, value)
    with tempfile.TemporaryDirectory() as folder:
        _assemble(Path(folder), bundle)
        host.upload_folder(space_id, Path(folder))


def allow_origin(host: SpaceHost, space_id: str, origin: str) -> None:
    """Let the browser pages at `origin` (the deployed frontend) call the Space's API."""
    host.set_variable(space_id, _env_name("cors_origins"), json.dumps([origin.rstrip("/")]))


def _assemble(folder: Path, bundle: Path) -> None:
    """The Space's files: its own, the backend's code and lock file, and the bundle."""
    for path in SPACE_FILES_DIR.iterdir():
        shutil.copy2(path, folder / path.name)
    for name in ("pyproject.toml", "uv.lock"):
        shutil.copy2(BACKEND_DIR / name, folder / name)
    shutil.copytree(
        BACKEND_DIR / "src",
        folder / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"),
    )
    shutil.copy2(bundle, folder / BUNDLE_NAME)
