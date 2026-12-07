"""Answer generation providers behind the `AnswerGenerator` interface."""

from echolens.config import Settings
from echolens.generation import AnswerGenerator


def build_generator(settings: Settings) -> AnswerGenerator:
    from echolens.generators.groq import GroqAnswerGenerator

    return GroqAnswerGenerator(api_key=settings.groq_api_key, model=settings.generator_model)
