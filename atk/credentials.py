"""Secure storage for local provider credentials."""
from __future__ import annotations

import sys

_SERVICE_NAME = "atk-non-vba"
_OPENAI_USERNAME = "openai-api-key"
_GEMINI_USERNAME = "gemini-api-key"


def _keyring_module():
    try:
        import keyring
    except ImportError as exc:
        raise RuntimeError("Paket keyring belum terpasang.") from exc

    if sys.platform == "win32":
        try:
            from keyring.backends.Windows import WinVaultKeyring
        except ImportError as exc:
            raise RuntimeError("Windows Credential Manager tidak tersedia.") from exc
        backend = keyring.get_keyring()
        if not isinstance(backend, WinVaultKeyring):
            backend = WinVaultKeyring()
            keyring.set_keyring(backend)
    return keyring


def load_openai_api_key() -> str | None:
    try:
        return _keyring_module().get_password(_SERVICE_NAME, _OPENAI_USERNAME)
    except Exception:
        return None


def save_openai_api_key(api_key: str) -> None:
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("Masukkan API key OpenAI terlebih dahulu.")
    _keyring_module().set_password(_SERVICE_NAME, _OPENAI_USERNAME, cleaned)


def delete_openai_api_key() -> None:
    keyring = _keyring_module()
    if keyring.get_password(_SERVICE_NAME, _OPENAI_USERNAME) is None:
        return
    keyring.delete_password(_SERVICE_NAME, _OPENAI_USERNAME)


def load_gemini_api_key() -> str | None:
    try:
        return _keyring_module().get_password(_SERVICE_NAME, _GEMINI_USERNAME)
    except Exception:
        return None


def save_gemini_api_key(api_key: str) -> None:
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("Masukkan API key Gemini terlebih dahulu.")
    _keyring_module().set_password(_SERVICE_NAME, _GEMINI_USERNAME, cleaned)


def delete_gemini_api_key() -> None:
    keyring = _keyring_module()
    if keyring.get_password(_SERVICE_NAME, _GEMINI_USERNAME) is None:
        return
    keyring.delete_password(_SERVICE_NAME, _GEMINI_USERNAME)
