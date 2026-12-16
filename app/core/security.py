"""Token generation and hashing.

Tokens are random, opaque bearer strings. The server stores only their SHA-256
hash, so a leaked database dump does not leak usable credentials, and the raw
token exists only in the caller's hands (shown once when generated).

SHA-256 (not bcrypt/argon2) is appropriate here: the tokens are 256-bit random
values, not human passwords, so there is nothing to brute-force and lookups
stay a single indexed equality match.
"""

import hashlib
import secrets

TOKEN_PREFIX = "pl_"  # makes Payline tokens recognisable in secret scanners


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
