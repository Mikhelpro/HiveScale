"""Password, session, device-credential and pairing primitives."""
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from .models import MqttCredential

_hasher = PasswordHasher()
_DUMMY = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(stored: str | None, password: str) -> bool:
    """Always does the same work, so timing does not reveal whether an account exists."""
    try:
        return _hasher.verify(stored or _DUMMY, password) and stored is not None
    except Argon2Error:
        return False


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def mqtt_credential(username: str, password: str, is_service=False) -> MqttCredential:
    salt = secrets.token_hex(16)
    return MqttCredential(username=username, salt=salt, password_hash=sha256(salt + password), is_service=is_service)


def new_setup_code() -> str:
    """80 random bits in an unambiguous alphabet, printed on a label kept apart from the QR code."""
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    raw = "".join(secrets.choice(alphabet) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def pairing_key(setup_code: str) -> str:
    code = "".join(c for c in setup_code.upper() if c.isalnum())
    return sha256("hivescale-pair-v1|" + code)


def claim_proof(key: str, device_id: str, nonce: str) -> str:
    """Computed by the board from its own setup code and compared by the server."""
    return hmac.new(key.encode(), f"{device_id}:{nonce}".encode(), hashlib.sha256).hexdigest()


same = hmac.compare_digest
