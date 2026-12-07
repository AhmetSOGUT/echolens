"""File upload Source adapter: stores an uploaded audio or video file for ingestion."""

import uuid
from pathlib import Path, PurePath

import anyio
from fastapi import UploadFile

_CHUNK_BYTES = 1024 * 1024


class UploadRejected(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _is_media(content_type: str | None) -> bool:
    return content_type is not None and content_type.split("/")[0] in {"audio", "video"}


async def store_upload(
    upload: UploadFile, *, source_id: uuid.UUID, uploads_dir: Path, max_bytes: int
) -> tuple[str, Path]:
    """Validate and save an upload; return its title (the file name) and where it was stored."""
    if not _is_media(upload.content_type):
        raise UploadRejected(415, "Only audio and video files can be uploaded.")

    title = PurePath(upload.filename or "upload").name
    await anyio.Path(uploads_dir).mkdir(parents=True, exist_ok=True)
    path = uploads_dir / f"{source_id}{PurePath(title).suffix.lower()}"

    written = 0
    async with await anyio.open_file(path, "wb") as out:
        while (chunk := await upload.read(_CHUNK_BYTES)) and written <= max_bytes:
            written += len(chunk)
            await out.write(chunk)

    if written > max_bytes:
        await anyio.Path(path).unlink(missing_ok=True)
        raise UploadRejected(413, "The file is too large.")
    if written == 0:
        await anyio.Path(path).unlink(missing_ok=True)
        raise UploadRejected(422, "The file is empty.")
    return title, path
