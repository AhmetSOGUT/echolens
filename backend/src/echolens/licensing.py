"""The license guard: whether a video may be ingested under the deployment's license policy.

YouTube licenses are set per video, so each video's license is checked when it is ingested,
never assumed for its channel.

- `warn` (the default, for self-hosting): every video is ingested; one that isn't Creative
  Commons carries a warning.
- `cc-only` (the public demo): a video that isn't Creative Commons is refused.
"""

from typing import Literal

from echolens.sources import VideoMetadata

LicensePolicy = Literal["warn", "cc-only"]


class LicenseRejected(Exception):
    """The policy refuses the video. Carries its metadata, so the Source can still show
    which video it was and its license."""

    def __init__(self, video: VideoMetadata) -> None:
        super().__init__(
            f"This video is {_describe(video.license)}, and this EchoLens only ingests "
            "Creative Commons videos (ECHOLENS_LICENSE_POLICY=cc-only)."
        )
        self.video = video


def is_creative_commons(license: str | None) -> bool:
    """Whether a license, as the platform reports it, is a Creative Commons one."""
    return license is not None and "creative commons" in license.lower()


def license_warning(license: str | None) -> str | None:
    """What a user should know before reusing the video's content; None for Creative
    Commons."""
    if is_creative_commons(license):
        return None
    return (
        f"This video is {_describe(license)}: it is not licensed under Creative Commons, "
        "so reusing or redistributing its content may not be allowed."
    )


def check_license(video: VideoMetadata, policy: LicensePolicy) -> None:
    """Raise LicenseRejected when the policy refuses the video."""
    if policy == "cc-only" and not is_creative_commons(video.license):
        raise LicenseRejected(video)


def _describe(license: str | None) -> str:
    """The license as a sentence fragment: “under …”."""
    return f"under “{license}”" if license else "under the standard YouTube license"
