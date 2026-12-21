"""Secure storage for Cloudflare credentials.

Credentials are stored in the operating system's credential manager through
``keyring`` (Windows Credential Manager on Windows, Keychain on macOS,
Secret Service on Linux). Environment variables are used only as a fallback
when no stored credentials exist, so a user who prefers a ``.env`` file still
works.

The functions here never log or return secrets beyond the caller that asked
for them, and every write validates its inputs before touching the keyring.
"""

from __future__ import annotations

import os

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE_NAME = "AnimeSubtitle"
ACCOUNT_ID_KEY = "account_id"
API_TOKEN_KEY = "api_token"

ENV_ACCOUNT_ID = "CLOUDFLARE_ACCOUNT_ID"
ENV_API_TOKEN = "CLOUDFLARE_API_TOKEN"


def _clean(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _read_keyring() -> tuple[str | None, str | None]:
    """Read the two stored fields from the OS keyring without raising."""
    try:
        account_id = _clean(keyring.get_password(SERVICE_NAME, ACCOUNT_ID_KEY)) or None
        api_token = _clean(keyring.get_password(SERVICE_NAME, API_TOKEN_KEY)) or None
    except KeyringError:
        return None, None
    return account_id, api_token


def _read_env() -> tuple[str | None, str | None]:
    account_id = _clean(os.getenv(ENV_ACCOUNT_ID)) or None
    api_token = _clean(os.getenv(ENV_API_TOKEN)) or None
    return account_id, api_token


def save_credentials(account_id: str, api_token: str) -> None:
    """Persist Cloudflare credentials to the OS keyring.

    Raises ``ValueError`` for empty inputs and ``RuntimeError`` if the
    platform keyring is unavailable.
    """
    account_id = _clean(account_id)
    api_token = _clean(api_token)

    if not account_id:
        raise ValueError("Account ID cannot be empty.")
    if not api_token:
        raise ValueError("API Token cannot be empty.")

    try:
        keyring.set_password(SERVICE_NAME, ACCOUNT_ID_KEY, account_id)
        keyring.set_password(SERVICE_NAME, API_TOKEN_KEY, api_token)
    except KeyringError as exc:
        raise RuntimeError(
            f"Could not save credentials to the system keyring: {exc}"
        ) from exc


def get_credentials() -> tuple[str | None, str | None]:
    """Return ``(account_id, api_token)`` from the keyring or environment.

    Keyring values take precedence per field. Environment variables are
    consulted only for the field that is missing from the keyring, so a
    partial keyring entry still works when the counterpart lives in the
    environment.
    """
    keyring_account, keyring_token = _read_keyring()
    env_account, env_token = _read_env()

    account_id = keyring_account if keyring_account else env_account
    api_token = keyring_token if keyring_token else env_token
    return account_id, api_token


def delete_credentials() -> None:
    """Remove stored credentials from the keyring. Safe to call repeatedly."""
    for key in (ACCOUNT_ID_KEY, API_TOKEN_KEY):
        try:
            keyring.delete_password(SERVICE_NAME, key)
        except PasswordDeleteError:
            pass
        except KeyringError as exc:
            raise RuntimeError(
                f"Could not delete credentials from the system keyring: {exc}"
            ) from exc


def has_credentials() -> bool:
    """Return True when both an account ID and an API token are available."""
    account_id, api_token = get_credentials()
    return bool(account_id and api_token)


def get_credential_source() -> str:
    """Report where the current credentials come from, for diagnostics.

    Returns one of:

    * ``"keyring"``     — both fields come from the OS keyring
    * ``"environment"`` — both fields come from environment variables
    * ``"mixed"``       — one field from keyring, the other from environment
    * ``"none"``        — at least one field is missing, ``has_credentials``
                          would return False
    """
    keyring_account, keyring_token = _read_keyring()
    env_account, env_token = _read_env()

    account_id = keyring_account if keyring_account else env_account
    api_token = keyring_token if keyring_token else env_token

    if not account_id or not api_token:
        return "none"

    account_from_keyring = bool(keyring_account)
    token_from_keyring = bool(keyring_token)

    if account_from_keyring and token_from_keyring:
        return "keyring"
    if not account_from_keyring and not token_from_keyring:
        return "environment"
    return "mixed"