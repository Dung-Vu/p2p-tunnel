#!/usr/bin/env python3
"""
Remote Access Tunnel — 2FA Authentication Module
TOTP (Time-based One-Time Password) for two-factor authentication.

Usage:
    from auth_2fa import TOTPAuth
    totp = TOTPAuth()
    secret = totp.generate_secret()  # Store this securely
    uri = totp.get_uri(secret, "user@tunnel")  # For QR code
    is_valid = totp.verify(secret, "123456")  # Verify 6-digit code
"""

import hashlib
import hmac
import struct
import time
import base64
import os
import json
from pathlib import Path


class TOTPAuth:
    """TOTP (RFC 6238) implementation — no external dependencies."""

    DIGITS = 6
    PERIOD = 30
    ALGORITHM = 'sha1'
    WINDOW = 1  # Allow ±1 period for clock skew

    def generate_secret(self, length: int = 20) -> str:
        """Generate a random TOTP secret (base32 encoded)."""
        raw = os.urandom(length)
        return base64.b32encode(raw).decode('ascii').rstrip('=')

    def get_uri(self, secret: str, account: str, issuer: str = 'RemoteTunnel') -> str:
        """Generate otpauth:// URI for QR code scanners."""
        return (
            f'otpauth://totp/{issuer}:{account}'
            f'?secret={secret}'
            f'&issuer={issuer}'
            f'&algorithm={self.ALGORITHM.upper()}'
            f'&digits={self.DIGITS}'
            f'&period={self.PERIOD}'
        )

    def _hotp(self, secret: str, counter: int) -> str:
        """Generate HOTP value (RFC 4226)."""
        # Decode base32 secret (with padding)
        secret_bytes = base64.b32decode(secret.upper() + '=' * (-len(secret) % 8))

        # Counter as 8-byte big-endian
        counter_bytes = struct.pack('>Q', counter)

        # HMAC-SHA1
        h = hmac.new(secret_bytes, counter_bytes, hashlib.sha1).digest()

        # Dynamic truncation
        offset = h[-1] & 0x0F
        code = struct.unpack('>I', h[offset:offset + 4])[0] & 0x7FFFFFFF

        # Modulo to get N digits
        return str(code % (10 ** self.DIGITS)).zfill(self.DIGITS)

    def generate(self, secret: str, timestamp: float | None = None) -> str:
        """Generate current TOTP code."""
        ts = timestamp or time.time()
        counter = int(ts // self.PERIOD)
        return self._hotp(secret, counter)

    def verify(self, secret: str, code: str, timestamp: float | None = None) -> bool:
        """Verify a TOTP code, allowing ±window periods for clock skew."""
        ts = timestamp or time.time()
        counter = int(ts // self.PERIOD)

        for offset in range(-self.WINDOW, self.WINDOW + 1):
            if self._hotp(secret, counter + offset) == code.zfill(self.DIGITS):
                return True
        return False


class TwoFactorManager:
    """Manage 2FA setup and verification for tunnel users."""

    def __init__(self, config_dir: str | None = None):
        self.totp = TOTPAuth()
        self.config_dir = Path(config_dir or os.path.expanduser('~/.tunnel'))
        self.config_file = self.config_dir / '2fa.json'
        self._config = self._load_config()

    def _load_config(self) -> dict:
        try:
            if self.config_file.exists():
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            pass
        return {'enabled': False, 'secret': '', 'backup_codes': []}

    def _save_config(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, 'w', encoding='utf-8') as f:
            json.dump(self._config, f, indent=2)
        # Security: Restrict file permissions to owner-only
        try:
            self.config_file.chmod(0o600)
        except (OSError, AttributeError):
            pass  # Windows doesn't support Unix permissions

    @property
    def is_enabled(self) -> bool:
        return self._config.get('enabled', False)

    def setup(self) -> dict:
        """Generate new 2FA secret and backup codes."""
        secret = self.totp.generate_secret()
        backup_codes = [
            base64.b32encode(os.urandom(5)).decode('ascii')[:8]
            for _ in range(8)
        ]

        self._config = {
            'enabled': True,
            'secret': secret,
            'backup_codes': backup_codes,
        }
        self._save_config()

        return {
            'secret': secret,
            'uri': self.totp.get_uri(secret, 'tunnel'),
            'backup_codes': backup_codes,
        }

    def verify(self, code: str) -> bool:
        """Verify a 2FA code (TOTP or backup code)."""
        if not self.is_enabled:
            return True  # 2FA not enabled, always pass

        secret = self._config.get('secret', '')

        # Try TOTP first
        if self.totp.verify(secret, code):
            return True

        # Try backup codes
        backup_codes = self._config.get('backup_codes', [])
        if code.upper() in [c.upper() for c in backup_codes]:
            # Remove used backup code
            self._config['backup_codes'] = [
                c for c in backup_codes if c.upper() != code.upper()
            ]
            self._save_config()
            return True

        return False

    def disable(self) -> None:
        """Disable 2FA."""
        self._config = {'enabled': False, 'secret': '', 'backup_codes': []}
        self._save_config()
