"""Reviewed Apple silicon releases. GitHub's latest tag is informational only."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Release:
    archive: str
    executable: str
    incremental_observations: bool  # desktop_observe accepts ROI and incremental JPEG observations


DEFAULT = "0.4.1"
SUPPORTED = {
    "0.4.1": Release(
        "ac26897444fafcc3293e45ff486a774e16a71e9b2b8cd2c8c7f46e4036376ee3",
        "f5eef29ac5415812319df50666b694e8b076ed087e1876c08d68b1b45041c39f",
        incremental_observations=True),
    "0.4.0": Release(
        "726eefe14506d3f5a627aa057bf930af58cc1e002e9d81d744d1926808361cee",
        "8752453a86e7cd00d11f558a6fa30bfa57aa1dad3a5ef07be8439a9c78464ce4",
        incremental_observations=True),
    "0.3.0": Release(
        "b28a081acd06cdb6aee1afe5ee6208f8acec374d2102eda5fdbfbe5604406ddf",
        "51aa27048815f0117f7ed1f692b6c781e548de7f3c57eb570b8b224c707956e8",
        incremental_observations=False),
}
