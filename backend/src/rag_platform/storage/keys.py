import re
import secrets

KEY_PATTERN = re.compile(r"^blobs/[0-9a-f]{32}$")


def new_storage_key() -> str:
    return f"blobs/{secrets.token_hex(16)}"


def validate_storage_key(key: str) -> str:
    if not KEY_PATTERN.fullmatch(key):
        raise ValueError("Storage key is invalid.")
    return key
