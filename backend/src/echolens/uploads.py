"""Source adapters: turn what the user added into media on disk plus metadata.

The file upload adapter lives here; the YouTube adapter is in `echolens.youtube`.
"""

import uuid
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Protocol

import anyio
from fastapi import UploadFile

from echolens.ingestion import SourceKind, VideoMetadata

_CHUNK_BYTES = 1024 * 1024

# Browsers send `application/octet-stream` for some media types (e.g. .m4a, .mkv, .opus).
MEDIA_EXTENSIONS = frozenset(
    {
        ".aac", ".aiff", ".avi", ".flac", ".m4a", ".m4v", ".mkv", ".mov", ".mp3", ".mp4",
        ".mpeg", ".mpga", ".oga", ".ogg", ".opus", ".wav", ".weba", ".webm", ".wma", ".wmv",
    }
)  # fmt: skip


@dataclass(frozen=True)
class FetchedMedia:
    kind: SourceKind
    title: str
    path: Path
    video: VideoMetadata | None = None


class SourceAdapter(Protocol):
    async def fetch(self, source_id: uuid.UUID, media_dir: Path) -> FetchedMedia:
        """Store the Source's media under `media_dir` and describe it."""
        ...


class SourceRejected(Exception):
    """What the user added can't become a Source. Subclasses say why."""


class NotMedia(SourceRejected):
    def __init__(self) -> None:
        super().__init__("Only audio and video files can be uploaded.")


class EmptyUpload(SourceRejected):
    def __init__(self) -> None:
        super().__init__("The file is empty.")


class UploadTooLarge(SourceRejected):
    def __init__(self) -> None:
        super().__init__("The file is too large.")


def _is_media(content_type: str | None, filename: str) -> bool:
    if content_type and content_type.split("/")[0] in {"audio", "video"}:
        return True
    return PurePath(filename).suffix.lower() in MEDIA_EXTENSIONS


class FileUploadAdapter:
    def __init__(self, upload: UploadFile, *, max_bytes: int) -> None:
        self._upload = upload
        self._max_bytes = max_bytes

    async def fetch(self, source_id: uuid.UUID, media_dir: Path) -> FetchedMedia:
        title = PurePath(self._upload.filename or "upload").name
        if not _is_media(self._upload.content_type, title):
            raise NotMedia()

        await anyio.Path(media_dir).mkdir(parents=True, exist_ok=True)
        path = media_dir / f"{source_id}{PurePath(title).suffix.lower()}"
        written = 0
        try:
            async with await anyio.open_file(path, "wb") as out:
                while chunk := await self._upload.read(_CHUNK_BYTES):
                    written += len(chunk)
                    if written > self._max_bytes:
                        raise UploadTooLarge()
                    await out.write(chunk)
            if written == 0:
                raise EmptyUpload()
        except BaseException:
            await anyio.Path(path).unlink(missing_ok=True)
            raise
        return FetchedMedia(kind="upload", title=title, path=path)
