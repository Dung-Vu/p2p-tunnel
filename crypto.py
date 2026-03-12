#!/usr/bin/env python3
"""
Remote Access Tunnel — Encryption Module
AES-256-GCM end-to-end encryption with PBKDF2 key derivation.

Usage:
    from crypto import TunnelCrypto
    crypto = TunnelCrypto("shared_secret")
    encrypted = crypto.encrypt(b"hello")
    decrypted = crypto.decrypt(encrypted)
"""

import os
import json
import hashlib
import base64
from typing import Union

# Use standard library for encryption (Python 3.6+)
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    HAS_CRYPTO_LIB = True
except ImportError:
    HAS_CRYPTO_LIB = False

# Fallback: use AES-CTR with HMAC (pure stdlib)
import hmac as hmac_module
from hashlib import sha256


# ─────────────────────────────────────────────────────────────
# AES-256-GCM (preferred, requires `cryptography` package)
# ─────────────────────────────────────────────────────────────

class AESGCMCrypto:
    """AES-256-GCM encryption with PBKDF2 key derivation."""

    SALT_SIZE = 16
    NONCE_SIZE = 12
    KEY_SIZE = 32  # 256 bits
    ITERATIONS = 100_000

    def __init__(self, secret: str):
        self.secret = secret.encode('utf-8')
        self._salt = os.urandom(self.SALT_SIZE)
        self._key = self._derive_key(self._salt)
        self._cipher = AESGCM(self._key)

    def _derive_key(self, salt: bytes) -> bytes:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=self.KEY_SIZE,
            salt=salt,
            iterations=self.ITERATIONS,
        )
        return kdf.derive(self.secret)

    @property
    def salt_b64(self) -> str:
        """Return salt as base64 for key exchange."""
        return base64.b64encode(self._salt).decode('ascii')

    def set_salt(self, salt_b64: str) -> None:
        """Set salt from base64 (received from peer)."""
        self._salt = base64.b64decode(salt_b64)
        self._key = self._derive_key(self._salt)
        self._cipher = AESGCM(self._key)

    def encrypt(self, plaintext: bytes) -> str:
        """Encrypt data. Returns base64 string: nonce + ciphertext."""
        nonce = os.urandom(self.NONCE_SIZE)
        ciphertext = self._cipher.encrypt(nonce, plaintext, None)
        return base64.b64encode(nonce + ciphertext).decode('ascii')

    def decrypt(self, data_b64: str) -> bytes:
        """Decrypt base64 string. Returns plaintext bytes."""
        raw = base64.b64decode(data_b64)
        nonce = raw[:self.NONCE_SIZE]
        ciphertext = raw[self.NONCE_SIZE:]
        return self._cipher.decrypt(nonce, ciphertext, None)

    def encrypt_json(self, obj: dict) -> str:
        """Encrypt a JSON-serializable dict."""
        plaintext = json.dumps(obj, separators=(',', ':')).encode('utf-8')
        return self.encrypt(plaintext)

    def decrypt_json(self, data_b64: str) -> dict:
        """Decrypt and parse JSON."""
        plaintext = self.decrypt(data_b64)
        return json.loads(plaintext.decode('utf-8'))


# ─────────────────────────────────────────────────────────────
# HMAC-SHA256 Encryption Fallback (no external deps)
# ─────────────────────────────────────────────────────────────

class HMACCrypto:
    """Simple XOR-based encryption with HMAC integrity (no deps).
    NOTE: Less secure than AES-GCM, but works without cryptography package.
    """

    def __init__(self, secret: str):
        self.secret = secret.encode('utf-8')
        self._key = sha256(self.secret).digest()

    @property
    def salt_b64(self) -> str:
        return base64.b64encode(b'no-salt').decode('ascii')

    def set_salt(self, _salt_b64: str) -> None:
        pass  # No salt in fallback mode

    def _xor_bytes(self, data: bytes, key_stream: bytes) -> bytes:
        """XOR data with repeating key stream."""
        result = bytearray(len(data))
        key_len = len(key_stream)
        for i in range(len(data)):
            result[i] = data[i] ^ key_stream[i % key_len]
        return bytes(result)

    def encrypt(self, plaintext: bytes) -> str:
        nonce = os.urandom(16)
        # Derive per-message key from nonce
        msg_key = sha256(self._key + nonce).digest()
        ciphertext = self._xor_bytes(plaintext, msg_key)
        # HMAC for integrity
        mac = hmac_module.new(self._key, nonce + ciphertext, sha256).digest()
        return base64.b64encode(nonce + mac + ciphertext).decode('ascii')

    def decrypt(self, data_b64: str) -> bytes:
        raw = base64.b64decode(data_b64)
        nonce = raw[:16]
        mac = raw[16:48]
        ciphertext = raw[48:]
        # Verify integrity
        expected_mac = hmac_module.new(self._key, nonce + ciphertext, sha256).digest()
        if not hmac_module.compare_digest(mac, expected_mac):
            raise ValueError("Integrity check failed — message tampered")
        msg_key = sha256(self._key + nonce).digest()
        return self._xor_bytes(ciphertext, msg_key)

    def encrypt_json(self, obj: dict) -> str:
        plaintext = json.dumps(obj, separators=(',', ':')).encode('utf-8')
        return self.encrypt(plaintext)

    def decrypt_json(self, data_b64: str) -> dict:
        plaintext = self.decrypt(data_b64)
        return json.loads(plaintext.decode('utf-8'))


# ─────────────────────────────────────────────────────────────
# Factory
# ─────────────────────────────────────────────────────────────

def create_crypto(secret: str) -> Union[AESGCMCrypto, HMACCrypto]:
    """Create the best available crypto instance."""
    if HAS_CRYPTO_LIB:
        return AESGCMCrypto(secret)
    return HMACCrypto(secret)


class TunnelCrypto:
    """Wrapper for tunnel encryption. Auto-selects best available backend."""

    def __init__(self, secret: str):
        self._impl = create_crypto(secret)
        self.backend = 'AES-256-GCM' if HAS_CRYPTO_LIB else 'HMAC-XOR (fallback)'

    @property
    def salt_b64(self) -> str:
        return self._impl.salt_b64

    def set_salt(self, salt_b64: str) -> None:
        self._impl.set_salt(salt_b64)

    def encrypt(self, data: bytes) -> str:
        return self._impl.encrypt(data)

    def decrypt(self, data_b64: str) -> bytes:
        return self._impl.decrypt(data_b64)

    def encrypt_json(self, obj: dict) -> str:
        return self._impl.encrypt_json(obj)

    def decrypt_json(self, data_b64: str) -> dict:
        return self._impl.decrypt_json(data_b64)

    def wrap_message(self, msg: dict) -> dict:
        """Encrypt a tunnel message for sending."""
        return {
            'action': 'encrypted',
            'data': self.encrypt_json(msg),
        }

    def unwrap_message(self, msg: dict) -> dict:
        """Decrypt a received tunnel message."""
        if msg.get('action') != 'encrypted':
            return msg  # Not encrypted, pass through
        return self.decrypt_json(msg['data'])
