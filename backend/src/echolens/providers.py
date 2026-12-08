"""Provider chains: each capability (transcribe, generate, ...) is served by an ordered chain
of providers. When one can't serve right now (its rate limit or quota was hit, or it isn't set
up), the next one in the chain is tried; the one that served is reported."""

import math
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class ServedBy:
    """The provider that served a request, and its model."""

    provider: str  # as named in the chain's setting, e.g. "groq"
    model: str


class Provider(Protocol):
    @property
    def served_by(self) -> ServedBy: ...


class ProviderUnavailable(Exception):
    """A provider can't serve right now: its rate limit or quota was hit, or it isn't set up
    (e.g. no API key). Another provider in the chain may still work. `retry_after_seconds`
    is when it may work again, when the provider says."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class ProvidersExhausted(Exception):
    """No provider in the chain could serve. Its message names each and why."""

    def __init__(
        self, capability: str, failures: Sequence[tuple[ServedBy, ProviderUnavailable]]
    ) -> None:
        reasons = (
            " ".join(
                f"{served_by.provider}: {with_reset_time(str(exc), exc.retry_after_seconds)}"
                for served_by, exc in failures
            )
            if failures
            else "No provider is configured."
        )
        super().__init__(f"Every {capability} provider is unavailable right now. {reasons}")
        self.failures = list(failures)


def retry_after(response: httpx.Response) -> float | None:
    """The seconds a rate-limited response asks to wait, when it says: in its Retry-After
    header, or (Google's APIs) as the `retryDelay` of the error in its body, e.g. "37s"."""
    seconds = _seconds(response.headers.get("retry-after"))
    if seconds is None:
        seconds = _seconds(_google_retry_delay(response).removesuffix("s"))
    return seconds


def _seconds(value: str | None) -> float | None:
    try:
        seconds = float(value or "")
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _google_retry_delay(response: httpx.Response) -> str:
    """The `retryDelay` in a Google API error body (an error object, or a list of them)."""
    try:
        body: Any = response.json()
        errors = body if isinstance(body, list) else [body]
        for error in errors:
            for detail in error["error"].get("details", []):
                if isinstance(delay := detail.get("retryDelay"), str):
                    return delay
    except (ValueError, LookupError, TypeError, AttributeError):
        pass
    return ""


def with_reset_time(reason: str, retry_after_seconds: float | None) -> str:
    """The reason, with when the provider's limit resets when known."""
    reason = reason.rstrip()
    if not reason.endswith((".", "!", "?")):
        reason += "."
    if retry_after_seconds is None:
        return reason
    return f"{reason} It resets in {_duration(retry_after_seconds)}."


def _duration(seconds: float) -> str:
    """Roughly, in words: "40 seconds", "3 minutes", "2 hours"."""
    if seconds < 60:
        whole = max(1, math.ceil(seconds))
        return f"{whole} second{'s' if whole != 1 else ''}"
    if seconds < 3600:
        minutes = math.ceil(seconds / 60)
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = math.ceil(seconds / 3600)
    return f"{hours} hour{'s' if hours != 1 else ''}"


async def first_available[P: Provider, R](
    capability: str, chain: Sequence[P], call: Callable[[P], Awaitable[R]]
) -> tuple[R, ServedBy]:
    """`call` the chain's providers in order until one serves; its result and who served.
    Raises ProvidersExhausted when every provider is unavailable. Other errors propagate."""
    failures: list[tuple[ServedBy, ProviderUnavailable]] = []
    for provider in chain:
        try:
            return await call(provider), provider.served_by
        except ProviderUnavailable as exc:
            failures.append((provider.served_by, exc))
    raise ProvidersExhausted(capability, failures)


async def stream_first_available[P: Provider, T](
    capability: str, chain: Sequence[P], open_stream: Callable[[P], AsyncIterator[T]]
) -> tuple[AsyncIterator[T], ServedBy]:
    """Like `first_available`, for streams: a provider serves once its stream yields its
    first item (or ends). Unavailability after that is an error like any other."""
    failures: list[tuple[ServedBy, ProviderUnavailable]] = []
    for provider in chain:
        stream = open_stream(provider)
        try:
            first = await anext(stream)
        except StopAsyncIteration:
            return _empty(), provider.served_by
        except ProviderUnavailable as exc:
            failures.append((provider.served_by, exc))
            continue
        return _prepend(first, stream), provider.served_by
    raise ProvidersExhausted(capability, failures)


async def _empty[T]() -> AsyncIterator[T]:
    return
    yield


async def _prepend[T](first: T, rest: AsyncIterator[T]) -> AsyncIterator[T]:
    yield first
    async for item in rest:
        yield item
