"""Shared version and privacy-preserving document fingerprint for score reviews."""
import hashlib

REVIEW_REVISION = "v3.1-evidence-20261230"

def fingerprint(value: str) -> str:
    return hashlib.sha256(" ".join(value.casefold().split()).encode()).hexdigest()
