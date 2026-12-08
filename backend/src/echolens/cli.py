"""The `echolens` command.

echolens setup             detect the hardware, choose a Hardware Profile, write the config
echolens download-models   download the configured local models (e.g. inside Docker)
echolens reindex           rebuild the search index from the stored transcripts
echolens eval ...          evaluate retrieval and answers on a golden set (see --help)
"""

import argparse
import asyncio
import sys
from pathlib import Path

from echolens import db
from echolens.chunk_index import ChunkIndex
from echolens.config import Settings
from echolens.embedders import build_embedder
from echolens.embedding import EmbeddingError
from echolens.evaluation import commands as evaluation
from echolens.hardware import detect_hardware
from echolens.ingestion import reindex
from echolens.models import LocalModelDownloader
from echolens.profiles import PROFILES
from echolens.setup import download_models, run_setup


class TerminalConsole:
    def ask(self, prompt: str) -> str:
        return input(prompt)

    def say(self, text: str) -> None:
        print(text)


def _default_env_file() -> Path:
    """The repository's `.env` (next to `.env.example`), from the repository or `backend/`."""
    for folder in (Path.cwd(), Path.cwd().parent):
        if (folder / ".env.example").exists():
            return folder / ".env"
    return Path.cwd() / ".env"


async def _reindex(settings: Settings, console: TerminalConsole) -> int:
    pool = await db.create_pool(settings.database_url)
    index = ChunkIndex(url=settings.qdrant_url, collection=settings.qdrant_collection)
    try:
        console.say("Rebuilding the index; searches find less until it finishes.")
        count = await reindex(pool, index, build_embedder(settings))
    except EmbeddingError as exc:
        console.say(f"Reindexing failed: {exc} Run it again to finish.")
        return 1
    finally:
        await index.close()
        await pool.close()
    console.say(f"Reindexed {count} Sources.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="echolens")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="choose a Hardware Profile and write the config")
    setup.add_argument("--profile", choices=list(PROFILES), help="skip the question which one")
    setup.add_argument("--env-file", type=Path, help="the config file (default: the repo's .env)")
    setup.add_argument(
        "--no-download", action="store_true", help="leave models to download on first use"
    )
    commands.add_parser("download-models", help="download the configured local models")
    commands.add_parser(
        "reindex",
        help="rebuild the search index from the stored transcripts (after switching "
        "embedding models, or to enable hybrid search on an older index)",
    )
    evaluation.add_commands(commands)
    args = parser.parse_args(argv)

    console = TerminalConsole()
    try:
        if args.command == "setup":
            env_file = args.env_file or _default_env_file()
            facts = detect_hardware()
            gpus = ", ".join(f"{g.name} ({g.vram_gb:g} GB)" for g in facts.gpus) or "none"
            console.say(
                f"Hardware: NVIDIA GPU: {gpus}; RAM: {facts.ram_gb:g} GB; "
                f"CPU: {facts.cpu_name}, {facts.cpu_cores} cores.\n"
            )
            run_setup(
                facts,
                console,
                env_file=env_file,
                downloader=LocalModelDownloader(Settings.from_file(env_file)),
                profile=args.profile,
                download=not args.no_download,
            )
            return 0
        settings = Settings()
        if args.command == "eval":
            return asyncio.run(evaluation.run(args, settings))
        if args.command == "reindex":
            return asyncio.run(_reindex(settings, console))
        arrived = download_models(settings, console, LocalModelDownloader(settings))
        return 0 if arrived else 1
    except (KeyboardInterrupt, EOFError):
        console.say("\nStopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
