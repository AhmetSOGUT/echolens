"""Deterministic stand-ins for the external providers, shared by the tests and the
end-to-end server."""

import hashlib
import math
import re
from collections.abc import AsyncIterator, Sequence
from datetime import date
from pathlib import Path
from typing import ClassVar

import anyio

from echolens.evaluation.drafting import FollowUpDraft
from echolens.evaluation.judging import Judgement
from echolens.generation import NO_ANSWER, TRANSLATIONS, CitableChunk
from echolens.providers import ServedBy
from echolens.rewriting import ConversationTurn
from echolens.sources import VideoMetadata
from echolens.speakers import Speakers
from echolens.transcription import Transcript, TranscriptionError, TranscriptSegment
from echolens.youtube import (
    DownloadedAudio,
    Playlist,
    PlaylistUnavailable,
    VideoCheck,
    watch_url,
)

CC_BY = "Creative Commons Attribution license (reuse allowed)"

# A three-minute talk, one sentence every 15 seconds.
_SENTENCES = [
    "Welcome back to the show.",
    "Our guest today builds search engines.",
    "We start with a quick history of databases.",
    "Relational systems ruled for decades.",
    "Then came document stores and key value stores.",
    "Machine learning changed what search means.",
    "Text is now turned into vectors.",
    "Similar meanings end up close together.",
    "That is the idea behind semantic search.",
    "Qdrant keeps those embeddings in collections.",
    "Each point carries a payload with metadata.",
    "Thanks for listening, see you next week.",
]
SEARCH_TALK = Transcript(
    language="en",
    segments=[
        TranscriptSegment(i * 15.0, (i + 1) * 15.0, text) for i, text in enumerate(_SENTENCES)
    ],
)


class FakeTranscriber:
    """Deterministic stand-in for Whisper: returns a fixed Transcript, or raises a given error.

    With `max_file_bytes` it enforces an upload limit like Groq's, rejecting larger files.
    """

    def __init__(
        self,
        transcript: Transcript | None = None,
        error: BaseException | None = None,
        *,
        max_file_bytes: int | None = None,
        provider: str = "fake",
    ) -> None:
        self.served_by = ServedBy(provider, "fake-whisper")
        self.transcript = transcript or Transcript(
            language="en",
            segments=[
                TranscriptSegment(0.0, 4.2, "Welcome to the show."),
                TranscriptSegment(4.2, 9.8, "Today we talk about retrieval augmented generation."),
            ],
        )
        self.error = error
        self.max_file_bytes = max_file_bytes
        self.calls: list[Path] = []
        self.sizes: list[int] = []  # the size of each file it was given

    async def transcribe(self, media_path: Path) -> Transcript:
        self.calls.append(media_path)
        size = (await anyio.Path(media_path).stat()).st_size
        self.sizes.append(size)
        if self.error:
            raise self.error
        if self.max_file_bytes is not None and size > self.max_file_bytes:
            raise TranscriptionError(f"The file is over the {self.max_file_bytes}-byte limit.")
        return self.transcript


class FakeYouTubeResolver:
    """Stand-in for yt-dlp: "downloads" a few bytes of audio for any video id and describes
    every video the same way (bar the given titles and licenses), lists the given playlists,
    or raises a given error (e.g. VideoUnavailable, PlaylistUnavailable)."""

    def __init__(
        self,
        *,
        error: BaseException | None = None,
        playlists: dict[str, Playlist] | None = None,
        titles: dict[str, str] | None = None,
        license: str | None = CC_BY,
        licenses: dict[str, str | None] | None = None,
    ) -> None:
        self.error = error
        self.playlists = playlists or {}
        self.titles = titles or {}  # per video id; others are "Search engines, explained"
        # Per video id; others have `license`. None: YouTube reports none (standard license).
        self.licenses = licenses or {}
        self.license = license
        self.calls: list[str] = []
        self.downloaded: list[str] = []  # the videos whose audio it "downloaded"

    async def list_playlist(self, playlist_id: str) -> Playlist:
        if self.error:
            raise self.error
        if playlist_id not in self.playlists:
            raise PlaylistUnavailable("This playlist could not be read.")
        return self.playlists[playlist_id]

    async def download_audio(
        self, video_id: str, destination: Path, *, check: VideoCheck | None = None
    ) -> DownloadedAudio:
        self.calls.append(video_id)
        if self.error:
            raise self.error
        metadata = VideoMetadata(
            video_id=video_id,
            url=watch_url(video_id),
            title=self.titles.get(video_id, "Search engines, explained"),
            channel="The Search Show",
            description="A conversation about how search works.",
            published_on=date(2024, 3, 15),
            duration_seconds=180.0,
            license=self.licenses.get(video_id, self.license),
        )
        if check is not None:
            check(metadata)
        path = destination.with_name(f"{destination.name}.webm")
        path.write_bytes(b"fake-opus-audio")
        self.downloaded.append(video_id)
        return DownloadedAudio(path=path, metadata=metadata)


class FakeSpeakerExtractor:
    """Stand-in for the LLM that names a recording's speakers: returns the given names, or
    raises a given error (e.g. SpeakerExtractionError)."""

    def __init__(
        self,
        speakers: Speakers | None = None,
        *,
        error: BaseException | None = None,
        provider: str = "fake",
    ) -> None:
        self.served_by = ServedBy(provider, "fake-model")
        self.speakers = speakers or Speakers()
        self.error = error
        self.calls: list[tuple[str, str]] = []  # (title, description)

    async def extract(self, title: str, description: str) -> Speakers:
        self.calls.append((title, description))
        if self.error:
            raise self.error
        return self.speakers


class FakeEmbedder:
    """Deterministic stand-in for bge-m3: a hashed bag of words, so texts that share words
    are similar and texts that share none score 0. Like bge-m3 it is multilingual, if only
    for the few Turkish words in `TURKISH`: each counts as its English translation."""

    DIMENSION = 4096
    TURKISH: ClassVar[dict[str, str]] = {
        "gömmeler": "embeddings",
        "nerede": "where",
        "saklanıyor": "keeps",
    }

    def __init__(self, *, error: Exception | None = None, blind_to_numbers: bool = False) -> None:
        self.error = error
        # Like a real embedding model, which captures meaning but not exact version numbers.
        self.blind_to_numbers = blind_to_numbers

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.DIMENSION
        for turkish_or_english in re.findall(r"\w+", text.lower()):
            if self.blind_to_numbers and re.search(r"\d", turkish_or_english):
                continue
            word = self.TURKISH.get(turkish_or_english, turkish_or_english)
            bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.DIMENSION
            vector[bucket] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.error:
            raise self.error
        return [self._vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class FakeReranker:
    """Deterministic stand-in for bge-reranker: a passage containing `prefers` scores 0.9,
    any other 0.1. Fails with `error`, when given."""

    def __init__(
        self, *, prefers: str = "", error: Exception | None = None, provider: str = "fake"
    ) -> None:
        self.served_by = ServedBy(provider, "fake-reranker")
        self.prefers = prefers
        self.error = error
        self.calls: list[tuple[str, list[str]]] = []

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        self.calls.append((query, list(passages)))
        if self.error:
            raise self.error
        return [0.9 if self.prefers and self.prefers in p else 0.1 for p in passages]


class FakeGenerator:
    """Deterministic stand-in for the LLM: answers from the top passage and cites it, or
    reports that the passages don't answer the question. Streams its reply word by word, or
    as the given `reply` pieces; `error_after` pieces in, it fails with `error` (at once when
    `error_after` is 0). `provider` and `model` name it in a provider chain.

    A question with Turkish letters is answered in Turkish ("Arşive göre: …"), and a cited
    passage in another language is "translated" by prefixing it with "(Türkçe) "."""

    def __init__(
        self,
        *,
        found: bool = True,
        reply: list[str] | None = None,
        error: Exception | None = None,
        error_after: int = 0,
        provider: str = "fake",
        model: str = "fake-model",
    ) -> None:
        self.served_by = ServedBy(provider, model)
        self.found = found
        self.reply = reply
        self.error = error
        self.error_after = error_after
        self.calls: list[tuple[str, list[CitableChunk]]] = []

    async def stream(self, question: str, passages: list[CitableChunk]) -> AsyncIterator[str]:
        self.calls.append((question, passages))
        top = passages[0]
        reply = f"{top.text} [{top.number}]" if self.found else NO_ANSWER
        if self.found and re.search("[çğıöşü]", question.lower()):
            translated = top.text if top.language == "tr" else f"(Türkçe) {top.text}"
            reply = f"Arşive göre: {translated} [{top.number}]"
            if top.language != "tr":
                reply += f"\n{TRANSLATIONS}\n[{top.number}] {translated}"
        pieces = self.reply or re.findall(r"\S+\s*", reply)
        for sent, word in enumerate(pieces):
            if self.error and sent == self.error_after:
                raise self.error
            yield word
        if self.error:
            raise self.error


class FakeQueryRewriter:
    """Stand-in for the LLM that makes a follow-up standalone: crudely, by adding the last
    turn's question in brackets, "<follow-up> (<last question>)". Or raises a given error."""

    def __init__(self, *, error: Exception | None = None, provider: str = "fake") -> None:
        self.served_by = ServedBy(provider, "fake-model")
        self.error = error
        self.calls: list[tuple[str, list[ConversationTurn]]] = []

    async def rewrite(self, question: str, history: Sequence[ConversationTurn]) -> str:
        self.calls.append((question, list(history)))
        if self.error:
            raise self.error
        return f"{question} ({history[-1].question})"


class FakeJudge:
    """Stand-in for the LLM judge: gives every answer the same scores, or raises an error."""

    def __init__(
        self,
        *,
        faithfulness: float = 1.0,
        relevance: float = 1.0,
        error: Exception | None = None,
        provider: str = "fake",
    ) -> None:
        self.served_by = ServedBy(provider, "fake-judge")
        self.scores = Judgement(faithfulness=faithfulness, relevance=relevance)
        self.error = error
        self.calls: list[tuple[str, str, list[str]]] = []

    async def judge(self, question: str, answer: str, evidence: Sequence[str]) -> Judgement:
        self.calls.append((question, answer, list(evidence)))
        if self.error:
            raise self.error
        return self.scores


class FakeDrafter:
    """Stand-in for the LLM that drafts golden questions: asks about the passage's first
    three words, in brackets with the language: "[tr] What about <words>?"."""

    def __init__(self, *, provider: str = "fake") -> None:
        self.served_by = ServedBy(provider, "fake-drafter")

    async def draft(self, passage: str, language: str) -> str:
        return f"[{language}] What about {' '.join(passage.split()[:3])}?"

    async def draft_follow_up(self, passage: str, language: str) -> FollowUpDraft:
        words = " ".join(passage.split()[:3])
        return FollowUpDraft(
            first_question=f"[{language}] Tell me about {words}",
            first_answer=f"[{language}] It says {words}.",
            follow_up=f"[{language}] And what else about it?",
            standalone=f"[{language}] What else about {words}?",
        )
