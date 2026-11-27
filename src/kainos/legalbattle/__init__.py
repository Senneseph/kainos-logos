"""kainos.legalbattle — the comparative benchmark's golden set (S3.1/M3.5).

The spend-free half of e7.legalbattle: the shared question set
(referenced legal-doom north-star goldens at the pin + the estate
GA goldens), the honest coverage report (a title not in the pinned
pack is a named gap, never a silent trust), and the set fingerprint
(the ledgered fact). The LLM runs themselves need approved spend (A5).
"""
from .loader import (
    DEFAULT_FIXTURES,
    GoldenQuestion,
    GoldenSetError,
    check_coverage,
    fingerprint,
    load_set,
)

__all__ = [
    "DEFAULT_FIXTURES",
    "GoldenQuestion",
    "GoldenSetError",
    "check_coverage",
    "fingerprint",
    "load_set",
]
