#!/usr/bin/env python3
"""
Remote Access Tunnel — Clipboard & Notifications Module
Sync clipboard and send connection alerts.
"""

import asyncio
import json
import platform
import os
from typing import Any


# ─────────────────────────────────────────────────────────────
# Clipboard
# ─────────────────────────────────────────────────────────────

async def get_clipboard() -> dict:
    """Get clipboard text content."""
    system = platform.system()
    try:
        if system == 'Windows':
            proc = await asyncio.create_subprocess_exec(
                'powershell', '-NoProfile', '-Command',
                'Get-Clipboard',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            return {'success': True, 'text': stdout.decode('utf-8').rstrip('\r\n')}
        elif system == 'Darwin':
            proc = await asyncio.create_subprocess_exec(
                'pbpaste',
                stdout=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            return {'success': True, 'text': stdout.decode('utf-8')}
        elif system == 'Linux':
            proc = await asyncio.create_subprocess_exec(
                'xclip', '-selection', 'clipboard', '-o',
                stdout=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            return {'success': True, 'text': stdout.decode('utf-8')}
        return {'success': False, 'error': f'Unsupported OS: {system}'}
    except Exception as e:
        return {'success': False, 'error': str(e)}


async def set_clipboard(text: str) -> dict:
    """Set clipboard text content."""
    system = platform.system()
    try:
        if system == 'Windows':
            proc = await asyncio.create_subprocess_exec(
                'powershell', '-NoProfile', '-Command',
                '$input | Set-Clipboard',
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(
                proc.communicate(input=text.encode('utf-8')),
                timeout=5,
            )
            return {'success': True}
        elif system == 'Darwin':
            proc = await asyncio.create_subprocess_exec(
                'pbcopy',
                stdin=asyncio.subprocess.PIPE,
            )
            proc.stdin.write(text.encode('utf-8'))  # type: ignore
            proc.stdin.close()  # type: ignore
            await asyncio.wait_for(proc.wait(), timeout=5)
            return {'success': True}
        elif system == 'Linux':
            proc = await asyncio.create_subprocess_exec(
                'xclip', '-selection', 'clipboard',
                stdin=asyncio.subprocess.PIPE,
            )
            proc.stdin.write(text.encode('utf-8'))  # type: ignore
            proc.stdin.close()  # type: ignore
            await asyncio.wait_for(proc.wait(), timeout=5)
            return {'success': True}
        return {'success': False, 'error': f'Unsupported OS: {system}'}
    except Exception as e:
        return {'success': False, 'error': str(e)}


# ─────────────────────────────────────────────────────────────
# Notifications
# ─────────────────────────────────────────────────────────────

class NotificationManager:
    """Send alerts about tunnel events."""

    def __init__(self, config: dict | None = None):
        self.config = config or {}
        self.telegram_token = self.config.get('telegram_token', '')
        self.telegram_chat_id = self.config.get('telegram_chat_id', '')
        self.discord_webhook = self.config.get('discord_webhook', '')

    async def notify(self, title: str, message: str, level: str = 'info') -> None:
        """Send notification through configured channels."""
        emoji = {'info': 'ℹ️', 'warning': '⚠️', 'error': '❌', 'success': '✅'}.get(level, '📢')
        full_msg = f"{emoji} {title}\n{message}"

        tasks = []
        if self.telegram_token and self.telegram_chat_id:
            tasks.append(self._send_telegram(full_msg))
        if self.discord_webhook:
            tasks.append(self._send_discord(full_msg))

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send_telegram(self, text: str) -> None:
        """Send Telegram message."""
        try:
            import urllib.request
            url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            data = json.dumps({
                'chat_id': self.telegram_chat_id,
                'text': text,
                'parse_mode': 'HTML',
            }).encode('utf-8')

            req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json'})

            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: urllib.request.urlopen(req, timeout=10),
            )
        except Exception:
            pass  # Silent fail for notifications

    async def _send_discord(self, text: str) -> None:
        """Send Discord webhook message."""
        try:
            import urllib.request
            data = json.dumps({'content': text}).encode('utf-8')
            req = urllib.request.Request(
                self.discord_webhook,
                data=data,
                headers={'Content-Type': 'application/json'},
            )
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: urllib.request.urlopen(req, timeout=10),
            )
        except Exception:
            pass

    async def on_connect(self, ip: str, hostname: str) -> None:
        """Alert: client connected."""
        await self.notify(
            'New Connection',
            f'Client <b>{ip}</b> connected to <b>{hostname}</b>',
            'success',
        )

    async def on_disconnect(self, ip: str) -> None:
        """Alert: client disconnected."""
        await self.notify('Disconnected', f'Client <b>{ip}</b> disconnected', 'info')

    async def on_auth_fail(self, ip: str) -> None:
        """Alert: authentication failure."""
        await self.notify(
            'Auth Failed',
            f'Failed auth attempt from <b>{ip}</b>',
            'warning',
        )
