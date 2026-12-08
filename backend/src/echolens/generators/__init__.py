"""Answer generation providers behind the `AnswerGenerator` interface."""

from echolens.config import Settings
from echolens.generation import AnswerGenerator
from echolens.rewriting import QueryRewriter
from echolens.speakers import SpeakerExtractor


def build_generator(settings: Settings) -> AnswerGenerator:
    from echolens.generators.groq import GroqAnswerGenerator

    return GroqAnswerGenerator(api_key=settings.groq_api_key, model=settings.generator_model)


def build_rewriter(settings: Settings) -> QueryRewriter:
    """Rewrites follow-ups with the answer generator's model (uses ECHOLENS_GROQ_API_KEY)."""
    from echolens.generators.groq import GroqQueryRewriter

    return GroqQueryRewriter(api_key=settings.groq_api_key, model=settings.generator_model)


def build_speaker_extractor(settings: Settings) -> SpeakerExtractor:
    """Names speakers with the answer generator's model (uses ECHOLENS_GROQ_API_KEY)."""
    from echolens.generators.groq import GroqSpeakerExtractor

    return GroqSpeakerExtractor(api_key=settings.groq_api_key, model=settings.generator_model)
