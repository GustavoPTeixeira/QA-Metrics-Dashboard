"""
Criptografia das credenciais das conexões salvas (Fernet: AES-128-CBC + HMAC-SHA256).

A chave vem de CONNECTION_SECRET_KEY. Sem ela (instalação self-hosted simples), é
gerada uma vez em CONNECTION_SECRET_KEY_FILE (padrão: .connection_secret.key) e
reutilizada. Guarde esse arquivo junto com o banco: sem a chave, as credenciais
salvas não podem ser lidas e precisam ser digitadas de novo.
"""
import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)

KEY_ENV = "CONNECTION_SECRET_KEY"
KEY_FILE_ENV = "CONNECTION_SECRET_KEY_FILE"
DEFAULT_KEY_FILE = ".connection_secret.key"


class SecretUnreadable(Exception):
    """As credenciais foram cifradas com outra chave (ou estão corrompidas)."""


def _load_key() -> bytes:
    env_key = os.getenv(KEY_ENV)
    if env_key:
        return env_key.encode()

    path = Path(os.getenv(KEY_FILE_ENV, DEFAULT_KEY_FILE))
    if path.exists():
        return path.read_bytes().strip()

    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    logger.warning("Generated a new connection encryption key at %s. Back it up with the database.", path)
    return key


@lru_cache
def _fernet() -> Fernet:
    return Fernet(_load_key())


def encrypt_json(data: dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt_json(token: str) -> dict[str, Any]:
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except InvalidToken as exc:
        raise SecretUnreadable("Saved credentials can't be read with the current encryption key.") from exc
