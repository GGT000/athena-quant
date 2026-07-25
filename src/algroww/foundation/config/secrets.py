"""Secret resolution (doc 09 §5.4).

Configuration holds *references* to secrets, never the secrets themselves. A
:class:`SecretResolver` turns a reference into the actual credential value at the
secure boundary, so the repository stays safe to share and credential material is
confined to the resolution mechanism. A failed resolution is a fail-fast
:class:`ConfigurationError`, never a silent proceed with a missing credential.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol

from algroww.foundation.core.errors import ConfigurationError


class SecretResolver(Protocol):
    """Resolves a secret *reference* to its value at the secure boundary."""

    def resolve(self, ref: str) -> str: ...


class EnvSecretResolver:
    """Resolves references against process environment variables.

    The reference *is* the environment variable name. Nothing is read from disk
    or the repository, keeping plaintext credentials out of version control.
    """

    def resolve(self, ref: str) -> str:
        value = os.environ.get(ref)
        if value is None or not value.strip():
            raise ConfigurationError(f"secret reference '{ref}' is not set in the environment")
        return value


class MappingSecretResolver:
    """Resolves references from an in-memory mapping.

    Intended for tests and deterministic fixtures, so credential wiring can be
    exercised without touching the real environment.
    """

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = dict(values)

    def resolve(self, ref: str) -> str:
        try:
            value = self._values[ref]
        except KeyError:
            raise ConfigurationError(f"secret reference '{ref}' is not present") from None
        if not value.strip():
            raise ConfigurationError(f"secret reference '{ref}' is empty")
        return value
