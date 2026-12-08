"""Deploying the public demo (#22): `echolens space deploy` puts the backend and the demo
archive's bundle on a Hugging Face Space, with the provider keys as the Space's secrets."""

import gzip
import json
from pathlib import Path
from typing import Literal

import pytest

from echolens.archive import FORMAT, VERSION
from echolens.config import Settings
from echolens.space import SpaceDeployError, allow_origin, deploy_space

BACKEND_DIR = Path(__file__).resolve().parents[1]


class FakeSpaces:
    """A Hugging Face that records what a deployment did to its Spaces."""

    def __init__(self) -> None:
        self.created: list[str] = []
        self.secrets: dict[str, str] = {}
        self.variables: dict[str, str] = {}
        self.uploaded: dict[str, bytes] = {}

    def create_space(self, space_id: str) -> None:
        self.created.append(space_id)

    def set_secret(self, space_id: str, key: str, value: str) -> None:
        self.secrets[key] = value

    def set_variable(self, space_id: str, key: str, value: str) -> None:
        self.variables[key] = value

    def upload_folder(self, space_id: str, folder: Path) -> None:
        self.uploaded = {
            path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*")
            if path.is_file()
        }


def _bundle(path: Path, embedding_model: str) -> Path:
    with gzip.open(path, "wt", encoding="utf-8") as out:
        header = {
            "record": "header",
            "format": FORMAT,
            "version": VERSION,
            "embedding_model": embedding_model,
        }
        out.write(json.dumps(header) + "\n")
    return path


def _settings(
    *,
    groq_api_key: str | None = None,
    gemini_api_key: str | None = None,
    openrouter_api_key: str | None = None,
    embedder: Literal["local", "gemini"] = "local",
    example_questions: list[str] | None = None,
) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        groq_api_key=groq_api_key,
        gemini_api_key=gemini_api_key,
        openrouter_api_key=openrouter_api_key,
        embedder=embedder,
        example_questions=example_questions or [],
    )


def test_a_deployment_uploads_the_backend_and_bundle_with_the_keys_as_secrets(
    tmp_path: Path,
) -> None:
    spaces = FakeSpaces()
    bundle = _bundle(tmp_path / "corpus.jsonl.gz", "BAAI/bge-m3")

    deploy_space(
        spaces,
        "maintainer/echolens",
        settings=_settings(groq_api_key="groq-key", openrouter_api_key="openrouter-key"),
        bundle=bundle,
    )

    assert spaces.created == ["maintainer/echolens"]
    assert spaces.secrets == {
        "ECHOLENS_GROQ_API_KEY": "groq-key",
        "ECHOLENS_OPENROUTER_API_KEY": "openrouter-key",
    }
    assert spaces.variables == {
        "ECHOLENS_EMBEDDER": "local",
        "ECHOLENS_EMBEDDING_MODEL": "BAAI/bge-m3",
    }
    assert spaces.uploaded["demo.jsonl.gz"] == bundle.read_bytes()
    assert (
        spaces.uploaded["src/echolens/api.py"] == (BACKEND_DIR / "src/echolens/api.py").read_bytes()
    )
    for name in ("Dockerfile", "README.md", "start.sh", "pyproject.toml", "uv.lock"):
        assert name in spaces.uploaded
    assert b"sdk: docker" in spaces.uploaded["README.md"]
    assert not any("__pycache__" in name for name in spaces.uploaded)


def test_a_bundle_from_another_embedding_model_is_refused_before_anything_changes(
    tmp_path: Path,
) -> None:
    spaces = FakeSpaces()
    bundle = _bundle(tmp_path / "corpus.jsonl.gz", "gemini-embedding-001")

    with pytest.raises(SpaceDeployError, match="gemini-embedding-001"):
        deploy_space(
            spaces, "maintainer/echolens", settings=_settings(groq_api_key="k"), bundle=bundle
        )

    assert spaces.created == []
    assert spaces.uploaded == {}


def test_a_file_that_isnt_a_bundle_is_refused(tmp_path: Path) -> None:
    not_a_bundle = tmp_path / "notes.jsonl.gz"
    not_a_bundle.write_bytes(b"not gzip")

    with pytest.raises(SpaceDeployError, match="can't be read"):
        deploy_space(
            FakeSpaces(),
            "maintainer/echolens",
            settings=_settings(groq_api_key="k"),
            bundle=not_a_bundle,
        )


def test_without_any_provider_key_the_demo_couldnt_answer_so_it_isnt_deployed(
    tmp_path: Path,
) -> None:
    spaces = FakeSpaces()

    with pytest.raises(SpaceDeployError, match="No provider key"):
        deploy_space(
            spaces,
            "maintainer/echolens",
            settings=_settings(),
            bundle=_bundle(tmp_path / "corpus.jsonl.gz", "BAAI/bge-m3"),
        )

    assert spaces.created == []


def test_a_bundle_embedded_with_gemini_makes_the_space_search_with_gemini(
    tmp_path: Path,
) -> None:
    spaces = FakeSpaces()

    deploy_space(
        spaces,
        "maintainer/echolens",
        settings=_settings(embedder="gemini", gemini_api_key="gemini-key"),
        bundle=_bundle(tmp_path / "corpus.jsonl.gz", "gemini-embedding-001"),
    )

    assert spaces.variables == {
        "ECHOLENS_EMBEDDER": "gemini",
        "ECHOLENS_GEMINI_EMBEDDING_MODEL": "gemini-embedding-001",
    }
    assert spaces.secrets == {"ECHOLENS_GEMINI_API_KEY": "gemini-key"}


def test_the_deployed_frontend_is_allowed_to_call_the_space() -> None:
    spaces = FakeSpaces()

    allow_origin(spaces, "maintainer/echolens", "https://echolens.vercel.app/")

    assert spaces.variables == {"ECHOLENS_CORS_ORIGINS": '["https://echolens.vercel.app"]'}


def test_the_demo_suggests_the_configured_example_questions(tmp_path: Path) -> None:
    spaces = FakeSpaces()

    deploy_space(
        spaces,
        "maintainer/echolens",
        settings=_settings(
            groq_api_key="k", example_questions=["Hibrit arama nedir?", "What is RAG?"]
        ),
        bundle=_bundle(tmp_path / "corpus.jsonl.gz", "BAAI/bge-m3"),
    )

    assert json.loads(spaces.variables["ECHOLENS_EXAMPLE_QUESTIONS"]) == [
        "Hibrit arama nedir?",
        "What is RAG?",
    ]


def test_a_gemini_bundle_without_a_gemini_key_couldnt_be_searched_so_it_isnt_deployed(
    tmp_path: Path,
) -> None:
    spaces = FakeSpaces()

    with pytest.raises(SpaceDeployError, match="Gemini key"):
        deploy_space(
            spaces,
            "maintainer/echolens",
            settings=_settings(embedder="gemini", groq_api_key="k"),
            bundle=_bundle(tmp_path / "corpus.jsonl.gz", "gemini-embedding-001"),
        )

    assert spaces.created == []
