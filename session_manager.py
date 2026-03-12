#!/usr/bin/env python3
"""
Remote Access Tunnel — Session Manager
Multi-session terminal support (like tmux).

Features:
  - Named sessions with separate shell processes
  - Session persistence across reconnects
  - Background tasks (commands continue running when client disconnects)
"""

import asyncio
import os
import platform
import time
from typing import Any
from collections import deque


class ShellSession:
    """A persistent shell session with output history."""

    MAX_HISTORY = 10000  # max lines to keep

    def __init__(self, name: str, cwd: str):
        self.name = name
        self.cwd = cwd
        self.created_at = time.time()
        self.last_active = time.time()
        self.output_history: deque[dict] = deque(maxlen=self.MAX_HISTORY)
        self.proc: asyncio.subprocess.Process | None = None
        self.is_running = False
        self._read_task: asyncio.Task | None = None

    async def start_command(self, command: str, notify_fn: Any) -> int | None:
        """Start a command in this session."""
        if self.proc and self.proc.returncode is None:
            # Kill existing process first
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self.proc.kill()

        self.last_active = time.time()
        self.is_running = True

        self.proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE,
            cwd=self.cwd,
        )

        # Start reading output
        self._read_task = asyncio.create_task(
            self._read_output(notify_fn)
        )

        return self.proc.pid

    async def _read_output(self, notify_fn: Any) -> None:
        """Read stdout/stderr and store in history + notify."""
        if not self.proc:
            return

        async def read_stream(stream: asyncio.StreamReader, stream_type: str) -> None:
            while True:
                line = await stream.readline()
                if not line:
                    break
                entry = {
                    'stream': stream_type,
                    'data': line.decode('utf-8', errors='replace'),
                    'ts': time.time(),
                }
                self.output_history.append(entry)
                try:
                    await notify_fn(self.name, entry)
                except Exception:
                    pass

        assert self.proc.stdout is not None
        assert self.proc.stderr is not None
        await asyncio.gather(
            read_stream(self.proc.stdout, 'stdout'),
            read_stream(self.proc.stderr, 'stderr'),
        )

        returncode = await self.proc.wait()
        self.is_running = False

        end_entry = {
            'stream': 'system',
            'data': f'[Process exited with code {returncode}]\n',
            'ts': time.time(),
        }
        self.output_history.append(end_entry)
        try:
            await notify_fn(self.name, end_entry)
        except Exception:
            pass

    async def send_input(self, data: str) -> bool:
        """Send stdin to the running process."""
        if self.proc and self.proc.returncode is None and self.proc.stdin:
            try:
                self.proc.stdin.write(data.encode('utf-8'))
                await self.proc.stdin.drain()
                self.last_active = time.time()
                return True
            except (BrokenPipeError, ConnectionResetError):
                pass
        return False

    async def kill(self) -> bool:
        """Kill the running process."""
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=3)
            except asyncio.TimeoutError:
                self.proc.kill()
            self.is_running = False
            return True
        return False

    def get_history(self, lines: int = 100) -> list[dict]:
        """Get recent output history."""
        return list(self.output_history)[-lines:]

    def to_dict(self) -> dict:
        """Serialize session info."""
        return {
            'name': self.name,
            'cwd': self.cwd,
            'is_running': self.is_running,
            'created_at': self.created_at,
            'last_active': self.last_active,
            'history_lines': len(self.output_history),
            'pid': self.proc.pid if self.proc and self.proc.returncode is None else None,
        }

    async def cleanup(self) -> None:
        """Cleanup resources."""
        await self.kill()
        if self._read_task and not self._read_task.done():
            self._read_task.cancel()


class SessionManager:
    """Manage multiple named shell sessions."""

    MAX_SESSIONS = 10

    def __init__(self, default_cwd: str):
        self.default_cwd = default_cwd
        self.sessions: dict[str, ShellSession] = {}
        self.active_session: str | None = None

    def create_session(self, name: str, cwd: str | None = None) -> ShellSession | None:
        """Create a new named session."""
        if name in self.sessions:
            return None  # Already exists
        if len(self.sessions) >= self.MAX_SESSIONS:
            return None  # Too many sessions

        session = ShellSession(name, cwd or self.default_cwd)
        self.sessions[name] = session
        if self.active_session is None:
            self.active_session = name
        return session

    def get_session(self, name: str | None = None) -> ShellSession | None:
        """Get a session by name, or the active session."""
        target = name or self.active_session
        if target:
            return self.sessions.get(target)
        return None

    def switch_session(self, name: str) -> bool:
        """Switch active session."""
        if name in self.sessions:
            self.active_session = name
            return True
        return False

    def delete_session(self, name: str) -> bool:
        """Delete a session."""
        session = self.sessions.pop(name, None)
        if session:
            asyncio.create_task(session.cleanup())
            if self.active_session == name:
                self.active_session = next(iter(self.sessions), None)
            return True
        return False

    def list_sessions(self) -> list[dict]:
        """List all sessions with info."""
        result = []
        for name, session in self.sessions.items():
            info = session.to_dict()
            info['is_active'] = name == self.active_session
            result.append(info)
        return result

    async def cleanup_all(self) -> None:
        """Cleanup all sessions."""
        for session in self.sessions.values():
            await session.cleanup()
        self.sessions.clear()
