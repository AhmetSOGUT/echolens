"""Language model providers (answers, query rewriting, speaker names), as ordered chains."""

from echolens.config import Settings
from echolens.generation import AnswerGenerator
from echolens.generators.chat import (
    CHAT_APIS,
    ChatAnswerGenerator,
    ChatClient,
    ChatQueryRewriter,
    ChatSpeakerExtractor,
    ollama_api,
)
from echolens.rewriting import QueryRewriter
from echolens.speakers import SpeakerExtractor


def chat_clients(settings: Settings) -> list[ChatClient]:
    """One client per provider in `ECHOLENS_GENERATION_CHAIN`, in its order."""
    keys_and_models = {
        "groq": (settings.groq_api_key, settings.groq_model),
        "gemini": (settings.gemini_api_key, settings.gemini_model),
        "openrouter": (settings.openrouter_api_key, settings.openrouter_model),
        "ollama": (None, settings.ollama_model),
    }
    apis = CHAT_APIS | {"ollama": ollama_api(settings.ollama_url)}
    clients = []
    for name in dict.fromkeys(settings.generation_chain):
        api_key, model = keys_and_models[name]
        clients.append(ChatClient(apis[name], api_key=api_key, model=model))
    return clients


def build_generators(settings: Settings) -> list[AnswerGenerator]:
    return [ChatAnswerGenerator(c) for c in chat_clients(settings)]


def build_rewriters(settings: Settings) -> list[QueryRewriter]:
    return [ChatQueryRewriter(c) for c in chat_clients(settings)]


def build_speaker_extractors(settings: Settings) -> list[SpeakerExtractor]:
    return [ChatSpeakerExtractor(c) for c in chat_clients(settings)]
