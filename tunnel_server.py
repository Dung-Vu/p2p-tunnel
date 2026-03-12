#!/usr/bin/env python3
"""
Remote Access Tunnel — Server
WebSocket server for secure remote machine control.
Compatible with Cloudflare Tunnel (HTTP/WSS).

Usage:
    python tunnel_server.py --port 8765 --secret "your_secret_key"
    python tunnel_server.py --port 8765 --secret "your_secret_key" --log server.log
"""

import asyncio
import json
import time
import hmac
import hashlib
import os
import sys
import base64
import platform
import argparse
import shutil
import signal
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from websockets.asyncio.server import serve as ws_serve
    from websockets.exceptions import ConnectionClosed
except ImportError:
    print('❌ websockets not installed. Run: pip install websockets')
    sys.exit(1)

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# Phase 5-10 modules (optional — graceful degradation)
try:
    from screen_capture import take_screenshot, get_process_list, kill_process as kill_remote_process
    HAS_SCREEN = True
except ImportError:
    HAS_SCREEN = False

try:
    from clipboard import get_clipboard, set_clipboard, NotificationManager
    HAS_CLIPBOARD = True
except ImportError:
    HAS_CLIPBOARD = False

try:
    from auth_2fa import TwoFactorManager
    HAS_2FA = True
except ImportError:
    HAS_2FA = False

try:
    from session_manager import SessionManager
    HAS_SESSIONS = True
except ImportError:
    HAS_SESSIONS = False

try:
    from port_forward import PortForwardServer
    HAS_PORT_FWD = True
except ImportError:
    HAS_PORT_FWD = False

try:
    from crypto import TunnelCrypto
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False


def fmt_time(s: float) -> str:
    if s < 60:
        return f'{int(s)}s'
    if s < 3600:
        return f'{int(s // 60)}m {int(s % 60)}s'
    return f'{int(s // 3600)}h {int((s % 3600) // 60)}m'


WS = Any  # websockets type alias to avoid deprecation warnings


class EncryptedWS:
    """Transparent proxy that encrypts/decrypts WebSocket messages."""

    def __init__(self, ws: WS, crypto: 'TunnelCrypto'):
        self._ws = ws
        self._crypto = crypto

    async def send(self, data: str) -> None:
        """Encrypt JSON string before sending."""
        try:
            msg = json.loads(data)
            wrapped = self._crypto.wrap_message(msg)
            await self._ws.send(json.dumps(wrapped))
        except (json.JSONDecodeError, ValueError):
            # Non-JSON data, send as-is
            await self._ws.send(data)

    async def recv(self) -> str:
        """Receive and decrypt if encrypted."""
        raw = await self._ws.recv()
        try:
            outer = json.loads(raw)
            if outer.get('action') == 'encrypted':
                decrypted = self._crypto.decrypt_json(outer['data'])
                return json.dumps(decrypted)
        except (json.JSONDecodeError, ValueError):
            pass
        return raw

    async def close(self, *args: Any, **kwargs: Any) -> None:
        await self._ws.close(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        """Proxy all other attributes to the real ws."""
        return getattr(self._ws, name)


# ─────────────────────────────────────────────────────────────
# Authentication Manager
# ─────────────────────────────────────────────────────────────

def _sanitize_log(text: str, max_len: int = 200) -> str:
    """Remove control characters and truncate for safe logging."""
    safe = ''.join(c if c.isprintable() or c in '\n\t' else '?' for c in text)
    return safe[:max_len]


class AuthManager:
    """HMAC-SHA256 challenge-response authentication with rate limiting."""

    MAX_ATTEMPTS = 5
    BAN_DURATION = 600       # 10 minutes
    TOKEN_TTL = 86400        # 24 hours

    def __init__(self, secret_key: str):
        self.secret_key = secret_key.encode('utf-8')
        self.sessions: dict[str, dict] = {}
        self.failed_attempts: dict[str, dict] = {}

    def is_banned(self, ip: str) -> bool:
        info = self.failed_attempts.get(ip)
        if not info:
            return False
        if info['count'] >= self.MAX_ATTEMPTS:
            if time.time() - info['last_attempt'] < self.BAN_DURATION:
                return True
            del self.failed_attempts[ip]
        return False

    def record_failure(self, ip: str) -> int:
        if ip not in self.failed_attempts:
            self.failed_attempts[ip] = {'count': 0, 'last_attempt': 0}
        self.failed_attempts[ip]['count'] += 1
        self.failed_attempts[ip]['last_attempt'] = time.time()
        return max(0, self.MAX_ATTEMPTS - self.failed_attempts[ip]['count'])

    def generate_challenge(self) -> str:
        return os.urandom(32).hex()

    def verify_response(self, challenge: str, response: str) -> bool:
        expected = hmac.new(
            self.secret_key,
            challenge.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, response)

    def create_session(self, ip: str) -> str:
        token = os.urandom(32).hex()
        self.sessions[token] = {
            'created': time.time(),
            'ip': ip,
            'last_active': time.time(),
        }
        return token

    def validate_token(self, token: str, ip: str = '') -> bool:
        """Validate token. Optionally enforce IP binding."""
        session = self.sessions.get(token)
        if not session:
            return False
        if time.time() - session['created'] > self.TOKEN_TTL:
            del self.sessions[token]
            return False
        # IP binding: reject if IP changed
        if ip and session['ip'] != ip:
            return False
        session['last_active'] = time.time()
        return True

    # validate_token moved above with IP binding support

    def cleanup(self) -> int:
        now = time.time()
        expired = [t for t, s in self.sessions.items()
                   if now - s['created'] > self.TOKEN_TTL]
        for t in expired:
            del self.sessions[t]
        return len(expired)


# ─────────────────────────────────────────────────────────────
# Tunnel Server
# ─────────────────────────────────────────────────────────────

class TunnelServer:
    def __init__(self, host: str, port: int, secret: str,
                 log_file: str | None = None, encrypt: bool = False):
        self.host = host
        self.port = port
        self.auth = AuthManager(secret)
        self.log_file = log_file
        self.encrypt = encrypt and HAS_CRYPTO
        self.secret = secret

        # Per-connection state
        self.working_dirs: dict[WS, str] = {}
        self.running_procs: dict[WS, asyncio.subprocess.Process] = {}
        self.stream_tasks: dict[WS, asyncio.Task] = {}

        # Multi-client tracking
        self.connected_clients: dict[WS, dict] = {}  # ws -> {ip, connected_at, last_active}

        # Phase 7: Session manager
        self.session_mgr = SessionManager(os.getcwd()) if HAS_SESSIONS else None

        # Phase 9: Notification manager
        self.notifier = NotificationManager() if HAS_CLIPBOARD else None

        # Phase 10: 2FA manager
        self.tfa = TwoFactorManager() if HAS_2FA else None

        # Phase 6: Port forward servers per client
        self.port_fwd: dict[WS, PortForwardServer] = {}

        # Phase 5: Per-client crypto instances
        self.client_crypto: dict[WS, TunnelCrypto] = {}

    # ── Logging ──────────────────────────────────────────────

    def log(self, msg: str, level: str = 'INFO') -> None:
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        line = f'[{ts}] [{level}] {msg}'
        print(line)
        if self.log_file:
            try:
                with open(self.log_file, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except OSError:
                pass

    # ── Authentication ───────────────────────────────────────

    async def authenticate(self, ws: WS) -> str | None:
        ip = ws.remote_address[0] if ws.remote_address else 'unknown'

        if self.auth.is_banned(ip):
            await ws.send(json.dumps({
                'action': 'auth_error',
                'message': 'Too many failed attempts. Try again later.',
            }))
            await ws.close()
            return None

        challenge = self.auth.generate_challenge()
        await ws.send(json.dumps({
            'action': 'auth_challenge',
            'challenge': challenge,
        }))

        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=30)
            msg = json.loads(raw)

            if msg.get('action') != 'auth_response':
                await ws.close()
                return None

            if self.auth.verify_response(challenge, msg.get('response', '')):
                token = self.auth.create_session(ip)

                # E2E encryption key exchange
                auth_result: dict = {
                    'action': 'auth_success',
                    'token': token,
                    'message': 'Authenticated successfully',
                    'encrypted': False,
                }
                # Per-client encryption: only if server has --encrypt AND client supports it
                client_supports_crypto = msg.get('supports_crypto', False)
                if self.encrypt and client_supports_crypto:
                    crypto = TunnelCrypto(self.secret)
                    self.client_crypto[ws] = crypto
                    auth_result['encrypted'] = True
                    auth_result['crypto_salt'] = crypto.salt_b64
                    auth_result['crypto_backend'] = crypto.backend
                    self.log(f'🔐 E2E encryption: {crypto.backend}')
                elif self.encrypt:
                    self.log(f'🔓 Client does not support crypto — plaintext mode')

                await ws.send(json.dumps(auth_result))
                self.log(f'✅ Auth OK — {ip}')
                return token

            remaining = self.auth.record_failure(ip)
            await ws.send(json.dumps({
                'action': 'auth_error',
                'message': f'Invalid secret key. {remaining} attempts remaining.',
            }))
            self.log(f'❌ Auth FAIL — {ip} ({remaining} left)', 'WARN')
            await ws.close()
            return None

        except (asyncio.TimeoutError, json.JSONDecodeError):
            self.log(f'⏱️ Auth timeout/bad data — {ip}', 'WARN')
            await ws.close()
            return None

    # ── Connection Handler ───────────────────────────────────

    async def handle_client(self, ws: WS) -> None:
        raw_ws = ws  # Keep original for dict keys
        ip = ws.remote_address[0] if ws.remote_address else 'unknown'
        self.log(f'📡 Connection from {ip}')

        token = await self.authenticate(ws)
        if not token:
            return

        # Wrap ws with encryption proxy if E2E is active
        crypto = self.client_crypto.get(ws)
        if crypto:
            ws = EncryptedWS(raw_ws, crypto)

        self.working_dirs[raw_ws] = os.getcwd()
        self.connected_clients[raw_ws] = {
            'ip': ip,
            'connected_at': time.time(),
            'last_active': time.time(),
        }
        clients_count = len(self.connected_clients)
        self.log(f'👥 Active clients: {clients_count}')

        try:
            async for raw in raw_ws:
                try:
                    # Decrypt incoming message
                    outer = json.loads(raw)
                    if crypto and outer.get('action') == 'encrypted':
                        msg = crypto.decrypt_json(outer['data'])
                    else:
                        msg = outer

                    if not self.auth.validate_token(msg.get('token', ''), ip):
                        await ws.send(json.dumps({
                            'action': 'error',
                            'message': 'Session expired. Reconnect required.',
                        }))
                        break

                    # Update last_active
                    if raw_ws in self.connected_clients:
                        self.connected_clients[raw_ws]['last_active'] = time.time()

                    action = msg.get('action', '')
                    await self._dispatch(ws, action, msg, ip)

                except json.JSONDecodeError:
                    await ws.send(json.dumps({
                        'action': 'error',
                        'message': 'Invalid JSON',
                    }))

        except ConnectionClosed:
            pass
        except Exception:
            pass
        finally:
            # Cleanup running processes for this client
            await self._kill_process(raw_ws)
            self.working_dirs.pop(raw_ws, None)
            self.connected_clients.pop(raw_ws, None)
            # Cleanup port forwards for this client
            pf = self.port_fwd.pop(raw_ws, None)
            if pf:
                await pf.close_all()
            # Cleanup crypto
            self.client_crypto.pop(raw_ws, None)
            clients_count = len(self.connected_clients)
            self.log(f'📴 Disconnected — {ip} (remaining: {clients_count})')

    # ── Encrypted Send Helper ────────────────────────────────

    async def _ws_send(self, ws: WS, msg: dict) -> None:
        """Send a message, encrypting if E2E is active for this client."""
        crypto = self.client_crypto.get(ws)
        if crypto:
            wrapped = crypto.wrap_message(msg)
            await ws.send(json.dumps(wrapped))
        else:
            await ws.send(json.dumps(msg))

    # ── Action Dispatcher ────────────────────────────────────

    async def _dispatch(self, ws: WS, action: str, msg: dict, ip: str) -> None:
        handlers: dict[str, Any] = {
            'ping':         self._h_ping,
            'shell':        self._h_shell,
            'shell_stream': self._h_shell_stream,
            'shell_input':  self._h_shell_input,
            'shell_kill':   self._h_shell_kill,
            'shell_resize': self._h_shell_resize,
            'cd':           self._h_cd,
            'fs_list':      self._h_fs_list,
            'fs_read':      self._h_fs_read,
            'fs_write':     self._h_fs_write,
            'fs_delete':    self._h_fs_delete,
            'fs_mkdir':     self._h_fs_mkdir,
            'sysinfo':      self._h_sysinfo,
            'clients':      self._h_clients,
            # Phase 8: Screen capture
            'screenshot':   self._h_screenshot,
            'processes':    self._h_processes,
            'kill_process': self._h_kill_remote_process,
            # Phase 9: Clipboard
            'clipboard_get': self._h_clipboard_get,
            'clipboard_set': self._h_clipboard_set,
            # Phase 7: Sessions
            'session_create': self._h_session_create,
            'session_list':   self._h_session_list,
            'session_switch': self._h_session_switch,
            'session_delete': self._h_session_delete,
            'session_run':    self._h_session_run,
            'session_input':  self._h_session_input,
            'session_kill':   self._h_session_kill,
            'session_history': self._h_session_history,
            # Phase 10: 2FA management
            '2fa_setup':    self._h_2fa_setup,
            '2fa_status':   self._h_2fa_status,
            '2fa_disable':  self._h_2fa_disable,
            # Phase 6: Port forwarding
            'port_forward_open':  self._h_pf_open,
            'port_forward_data':  self._h_pf_data,
            'port_forward_close': self._h_pf_close,
        }

        handler = handlers.get(action)
        if handler:
            detail = _sanitize_log(msg.get('command', msg.get('path', '')))
            self.log(f'⚡ [{ip}] {action} {detail}')
            try:
                await handler(ws, msg)
            except Exception as e:
                self.log(f'💥 Handler error ({action}): {e}', 'ERROR')
                # Don't leak internal details to client
                await ws.send(json.dumps({
                    'action': 'error',
                    'message': 'Internal server error',
                }))
        else:
            await ws.send(json.dumps({
                'action': 'error',
                'message': 'Unknown action',
            }))

    # ── Helpers ───────────────────────────────────────────────

    def _cwd(self, ws: WS) -> str:
        return self.working_dirs.get(ws, os.getcwd())

    def _resolve(self, ws: WS, path: str) -> str:
        """Resolve path relative to CWD. Returns empty string if unsafe."""
        resolved = os.path.normpath(os.path.join(self._cwd(ws), path))
        return resolved

    def _is_safe_path(self, path: str) -> bool:
        """Check if path is safe for file operations.
        Blocks system-critical directories."""
        normpath = os.path.normpath(path).replace('\\', '/').lower()
        # Block drive roots on Windows
        if len(normpath) <= 3 and ':' in normpath:
            return False
        # Block common system directories
        blocked = [
            'c:/windows', 'c:/program files', 'c:/program files (x86)',
            '/etc', '/usr', '/bin', '/sbin', '/boot', '/sys', '/proc',
            '/dev', '/var', '/root',
        ]
        for b in blocked:
            if normpath == b or normpath.startswith(b + '/'):
                return False
        return True

    async def _kill_process(self, ws: WS) -> None:
        """Kill any running process for this connection."""
        # Cancel stream task
        task = self.stream_tasks.pop(ws, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Kill process
        proc = self.running_procs.pop(ws, None)
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3)
                except asyncio.TimeoutError:
                    proc.kill()
            except ProcessLookupError:
                pass

    # ── Handlers ──────────────────────────────────────────────

    async def _h_ping(self, ws: WS, _msg: dict) -> None:
        await ws.send(json.dumps({
            'action': 'pong',
            'timestamp': time.time(),
            'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }))

    async def _h_shell(self, ws: WS, msg: dict) -> None:
        """Execute command and return all output at once (non-streaming)."""
        command = msg.get('command', '')
        if not command:
            await ws.send(json.dumps({'action': 'shell_result', 'error': 'No command'}))
            return

        cwd = self._cwd(ws)
        timeout = min(msg.get('timeout', 300), 600)

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)

            await ws.send(json.dumps({
                'action': 'shell_result',
                'command': command,
                'stdout': stdout.decode('utf-8', errors='replace'),
                'stderr': stderr.decode('utf-8', errors='replace'),
                'returncode': proc.returncode,
                'cwd': cwd,
            }))

        except asyncio.TimeoutError:
            proc.kill()
            await ws.send(json.dumps({
                'action': 'shell_result',
                'command': command,
                'error': f'Command timed out ({timeout}s)',
                'returncode': -1,
            }))
        except Exception as e:
            await ws.send(json.dumps({
                'action': 'shell_result',
                'command': command,
                'error': str(e),
                'returncode': -1,
            }))

    # ── Streaming Shell ──────────────────────────────────────

    async def _h_shell_stream(self, ws: WS, msg: dict) -> None:
        """Start a streaming shell session. Output is sent line-by-line."""
        command = msg.get('command', '')
        if not command:
            await ws.send(json.dumps({'action': 'stream_error', 'error': 'No command'}))
            return

        # Kill any existing process for this client
        await self._kill_process(ws)

        cwd = self._cwd(ws)

        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                stdin=asyncio.subprocess.PIPE,
                cwd=cwd,
            )

            self.running_procs[ws] = proc

            await ws.send(json.dumps({
                'action': 'stream_start',
                'command': command,
                'pid': proc.pid,
                'cwd': cwd,
            }))

            # Start background task to stream output
            task = asyncio.create_task(self._stream_output(ws, proc, command))
            self.stream_tasks[ws] = task

        except Exception as e:
            await ws.send(json.dumps({
                'action': 'stream_error',
                'command': command,
                'error': str(e),
            }))

    async def _stream_output(self, ws: WS, proc: asyncio.subprocess.Process,
                             command: str) -> None:
        """Background task: read stdout/stderr and stream to client."""
        try:
            async def read_stream(stream: asyncio.StreamReader, stream_type: str) -> None:
                while True:
                    line = await stream.readline()
                    if not line:
                        break
                    try:
                        await ws.send(json.dumps({
                            'action': 'stream_data',
                            'stream': stream_type,
                            'data': line.decode('utf-8', errors='replace'),
                        }))
                    except ConnectionClosed:
                        return

            # Read both stdout and stderr concurrently
            assert proc.stdout is not None
            assert proc.stderr is not None
            await asyncio.gather(
                read_stream(proc.stdout, 'stdout'),
                read_stream(proc.stderr, 'stderr'),
            )

            # Wait for process to finish
            returncode = await proc.wait()

            try:
                await ws.send(json.dumps({
                    'action': 'stream_end',
                    'command': command,
                    'returncode': returncode,
                }))
            except ConnectionClosed:
                pass

        except asyncio.CancelledError:
            # Task was cancelled (client disconnected or killed)
            pass
        finally:
            self.running_procs.pop(ws, None)
            self.stream_tasks.pop(ws, None)

    async def _h_shell_input(self, ws: WS, msg: dict) -> None:
        """Send stdin input to running process."""
        proc = self.running_procs.get(ws)
        if not proc or proc.returncode is not None:
            await ws.send(json.dumps({
                'action': 'stream_error',
                'error': 'No running process',
            }))
            return

        data = msg.get('data', '')
        if data and proc.stdin:
            try:
                proc.stdin.write(data.encode('utf-8'))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                await ws.send(json.dumps({
                    'action': 'stream_error',
                    'error': 'Process stdin closed',
                }))

    async def _h_shell_kill(self, ws: WS, msg: dict) -> None:
        """Kill the running process."""
        proc = self.running_procs.get(ws)
        if not proc or proc.returncode is not None:
            await ws.send(json.dumps({
                'action': 'shell_killed',
                'message': 'No running process',
            }))
            return

        sig = msg.get('signal', 'terminate')  # 'terminate' or 'kill'
        pid = proc.pid

        try:
            if sig == 'kill':
                proc.kill()
            else:
                if platform.system() == 'Windows':
                    proc.terminate()
                else:
                    # Kill entire process group on Unix
                    os.killpg(os.getpgid(pid), signal.SIGTERM)

            await ws.send(json.dumps({
                'action': 'shell_killed',
                'pid': pid,
                'signal': sig,
                'message': f'Process {pid} {sig}d',
            }))
        except (ProcessLookupError, PermissionError) as e:
            await ws.send(json.dumps({
                'action': 'shell_killed',
                'message': str(e),
            }))

    async def _h_shell_resize(self, ws: WS, _msg: dict) -> None:
        """Placeholder for terminal resize (future PTY support)."""
        await ws.send(json.dumps({'action': 'ok'}))

    # ── File System Handlers ─────────────────────────────────

    async def _h_cd(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '')
        if not path:
            await ws.send(json.dumps({'action': 'cd_result', 'error': 'No path'}))
            return

        new_path = self._resolve(ws, path)

        if os.path.isdir(new_path):
            self.working_dirs[ws] = new_path
            await ws.send(json.dumps({'action': 'cd_result', 'cwd': new_path}))
        else:
            await ws.send(json.dumps({
                'action': 'cd_result',
                'error': f'Not a directory: {new_path}',
            }))

    async def _h_fs_list(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '.')
        full_path = self._resolve(ws, path)

        try:
            entries = []
            for entry in os.scandir(full_path):
                try:
                    stat = entry.stat()
                    entries.append({
                        'name': entry.name,
                        'is_dir': entry.is_dir(),
                        'size': stat.st_size if entry.is_file() else 0,
                        'modified': stat.st_mtime,
                    })
                except PermissionError:
                    entries.append({
                        'name': entry.name,
                        'is_dir': entry.is_dir(),
                        'size': 0,
                        'modified': 0,
                        'error': 'Permission denied',
                    })

            entries.sort(key=lambda e: (not e['is_dir'], e['name'].lower()))

            await ws.send(json.dumps({
                'action': 'fs_list_result',
                'path': full_path,
                'entries': entries,
                'count': len(entries),
            }))

        except FileNotFoundError:
            await ws.send(json.dumps({
                'action': 'fs_list_result',
                'error': f'Not found: {full_path}',
            }))
        except PermissionError:
            await ws.send(json.dumps({
                'action': 'fs_list_result',
                'error': f'Permission denied: {full_path}',
            }))

    async def _h_fs_read(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '')
        full_path = self._resolve(ws, path)

        if not os.path.isfile(full_path):
            await ws.send(json.dumps({
                'action': 'fs_read_result',
                'error': f'File not found: {full_path}',
            }))
            return

        try:
            file_size = os.path.getsize(full_path)
            # Security: Block huge file downloads (100MB limit)
            max_size = 100 * 1024 * 1024
            if file_size > max_size:
                await ws.send(json.dumps({
                    'action': 'fs_read_result',
                    'error': f'File too large: {file_size} bytes (max {max_size})',
                }))
                return
            chunk_size = 1024 * 1024  # 1 MB
            filename = os.path.basename(full_path)
            total_chunks = max(1, (file_size + chunk_size - 1) // chunk_size)

            await ws.send(json.dumps({
                'action': 'fs_read_start',
                'filename': filename,
                'path': full_path,
                'size': file_size,
                'total_chunks': total_chunks,
            }))

            chunk_num = 0
            with open(full_path, 'rb') as f:
                while True:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    await ws.send(json.dumps({
                        'action': 'fs_read_chunk',
                        'filename': filename,
                        'chunk': chunk_num,
                        'data': base64.b64encode(chunk).decode('ascii'),
                        'size': len(chunk),
                    }))
                    chunk_num += 1

            await ws.send(json.dumps({
                'action': 'fs_read_done',
                'filename': filename,
                'total_chunks': chunk_num,
                'size': file_size,
            }))

        except PermissionError:
            await ws.send(json.dumps({
                'action': 'fs_read_result',
                'error': f'Permission denied: {full_path}',
            }))
        except Exception as e:
            self.log(f'fs_read error: {e}', 'ERROR')
            await ws.send(json.dumps({
                'action': 'fs_read_result',
                'error': 'Read failed',
            }))

    async def _h_fs_write(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '')
        data_b64 = msg.get('data', '')

        if not path:
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': 'No path provided',
            }))
            return

        full_path = self._resolve(ws, path)

        # Security: Block writes to system directories
        if not self._is_safe_path(full_path):
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': 'Access denied: protected path',
            }))
            return

        try:
            parent = os.path.dirname(full_path)
            if parent:
                os.makedirs(parent, exist_ok=True)

            data = base64.b64decode(data_b64)

            # Security: Block excessively large writes (50MB limit)
            max_write = 50 * 1024 * 1024
            if len(data) > max_write:
                await ws.send(json.dumps({
                    'action': 'fs_write_result',
                    'error': f'File too large: {len(data)} bytes (max {max_write})',
                }))
                return

            with open(full_path, 'wb') as f:
                f.write(data)

            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'path': full_path,
                'size': len(data),
                'success': True,
            }))
        except PermissionError:
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': 'Permission denied',
            }))
        except Exception as e:
            self.log(f'fs_write error: {e}', 'ERROR')
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': 'Write failed',
            }))

    async def _h_fs_delete(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '')
        if not path:
            await ws.send(json.dumps({
                'action': 'fs_delete_result',
                'error': 'No path provided',
            }))
            return

        full_path = self._resolve(ws, path)

        # Security: Block deletion of system directories
        if not self._is_safe_path(full_path):
            await ws.send(json.dumps({
                'action': 'fs_delete_result',
                'error': 'Access denied: protected path',
            }))
            return

        try:
            if os.path.isfile(full_path):
                os.remove(full_path)
            elif os.path.isdir(full_path):
                # Safety: refuse rmtree on large directories
                entry_count = sum(1 for _ in os.scandir(full_path))
                if entry_count > 1000:
                    await ws.send(json.dumps({
                        'action': 'fs_delete_result',
                        'error': f'Directory too large ({entry_count} entries). Use shell rm instead.',
                    }))
                    return
                shutil.rmtree(full_path)
            else:
                await ws.send(json.dumps({
                    'action': 'fs_delete_result',
                    'error': f'Not found: {full_path}',
                }))
                return

            await ws.send(json.dumps({
                'action': 'fs_delete_result',
                'path': full_path,
                'success': True,
            }))
        except Exception as e:
            await ws.send(json.dumps({
                'action': 'fs_delete_result',
                'error': str(e),
            }))

    async def _h_fs_mkdir(self, ws: WS, msg: dict) -> None:
        path = msg.get('path', '')
        if not path:
            await ws.send(json.dumps({
                'action': 'fs_mkdir_result',
                'error': 'No path provided',
            }))
            return

        full_path = self._resolve(ws, path)

        try:
            os.makedirs(full_path, exist_ok=True)
            await ws.send(json.dumps({
                'action': 'fs_mkdir_result',
                'path': full_path,
                'success': True,
            }))
        except Exception as e:
            await ws.send(json.dumps({
                'action': 'fs_mkdir_result',
                'error': str(e),
            }))

    async def _h_sysinfo(self, ws: WS, _msg: dict) -> None:
        info: dict = {
            'action': 'sysinfo_result',
            'hostname': platform.node(),
            'os': f'{platform.system()} {platform.release()}',
            'arch': platform.machine(),
            'python': platform.python_version(),
            'cwd': self._cwd(ws),
        }

        if HAS_PSUTIL:
            cpu_pct = psutil.cpu_percent(interval=0.5)
            mem = psutil.virtual_memory()

            disk_path = os.environ.get('SystemDrive', 'C:') + '\\' \
                if platform.system() == 'Windows' else '/'
            disk = psutil.disk_usage(disk_path)

            info.update({
                'cpu_percent': cpu_pct,
                'cpu_count': psutil.cpu_count(),
                'memory_total': mem.total,
                'memory_used': mem.used,
                'memory_percent': mem.percent,
                'disk_total': disk.total,
                'disk_used': disk.used,
                'disk_percent': disk.percent,
                'uptime': time.time() - psutil.boot_time(),
            })

        await ws.send(json.dumps(info))

    async def _h_clients(self, ws: WS, _msg: dict) -> None:
        """Return info about connected clients."""
        now = time.time()
        clients_info = []
        for client_ws, info in self.connected_clients.items():
            clients_info.append({
                'ip': info['ip'],
                'connected_since': fmt_time(now - info['connected_at']),
                'last_active': fmt_time(now - info['last_active']),
                'is_you': client_ws is ws,
                'has_process': client_ws in self.running_procs,
            })

        await ws.send(json.dumps({
            'action': 'clients_result',
            'clients': clients_info,
            'count': len(clients_info),
        }))

    # ── Phase 8: Screen Capture ──────────────────────────────

    async def _h_screenshot(self, ws: WS, _msg: dict) -> None:
        if not HAS_SCREEN:
            await ws.send(json.dumps({'action': 'screenshot_result', 'error': 'screen_capture module not available'}))
            return
        result = await take_screenshot()
        result['action'] = 'screenshot_result'
        await ws.send(json.dumps(result))

    async def _h_processes(self, ws: WS, msg: dict) -> None:
        if not HAS_SCREEN:
            await ws.send(json.dumps({'action': 'processes_result', 'error': 'screen_capture module not available'}))
            return
        sort_by = msg.get('sort', 'cpu')
        procs = await get_process_list(sort_by)
        await ws.send(json.dumps({'action': 'processes_result', 'processes': procs, 'count': len(procs)}))

    async def _h_kill_remote_process(self, ws: WS, msg: dict) -> None:
        if not HAS_SCREEN:
            await ws.send(json.dumps({'action': 'kill_process_result', 'error': 'screen_capture module not available'}))
            return
        pid = msg.get('pid')
        if not pid:
            await ws.send(json.dumps({'action': 'kill_process_result', 'error': 'No PID specified'}))
            return
        result = await kill_remote_process(int(pid))
        result['action'] = 'kill_process_result'
        await ws.send(json.dumps(result))

    # ── Phase 9: Clipboard ───────────────────────────────────

    async def _h_clipboard_get(self, ws: WS, _msg: dict) -> None:
        if not HAS_CLIPBOARD:
            await ws.send(json.dumps({'action': 'clipboard_result', 'error': 'clipboard module not available'}))
            return
        result = await get_clipboard()
        result['action'] = 'clipboard_result'
        await ws.send(json.dumps(result))

    async def _h_clipboard_set(self, ws: WS, msg: dict) -> None:
        if not HAS_CLIPBOARD:
            await ws.send(json.dumps({'action': 'clipboard_set_result', 'error': 'clipboard module not available'}))
            return
        text = msg.get('text', '')
        result = await set_clipboard(text)
        result['action'] = 'clipboard_set_result'
        await ws.send(json.dumps(result))

    # ── Phase 7: Sessions ────────────────────────────────────

    async def _session_notify(self, session_name: str, entry: dict) -> None:
        """Called when a session produces output — broadcast to all connected clients."""
        msg = json.dumps({
            'action': 'session_output',
            'session': session_name,
            'stream': entry.get('stream', 'stdout'),
            'data': entry.get('data', ''),
        })
        for client_ws in list(self.connected_clients.keys()):
            try:
                await client_ws.send(msg)
            except Exception:
                pass

    async def _h_session_create(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            await ws.send(json.dumps({'action': 'session_result', 'error': 'Sessions not available'}))
            return
        name = msg.get('name', f'session-{len(self.session_mgr.sessions)}')
        cwd = msg.get('cwd') or self._cwd(ws)
        session = self.session_mgr.create_session(name, cwd)
        if session:
            await ws.send(json.dumps({'action': 'session_created', 'name': name, 'cwd': cwd}))
        else:
            await ws.send(json.dumps({'action': 'session_result', 'error': f'Cannot create session "{name}" (exists or limit reached)'}))

    async def _h_session_list(self, ws: WS, _msg: dict) -> None:
        if not self.session_mgr:
            await ws.send(json.dumps({'action': 'session_list', 'sessions': [], 'error': 'Sessions not available'}))
            return
        sessions = self.session_mgr.list_sessions()
        await ws.send(json.dumps({'action': 'session_list', 'sessions': sessions, 'active': self.session_mgr.active_session}))

    async def _h_session_switch(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('name', '')
        ok = self.session_mgr.switch_session(name)
        await ws.send(json.dumps({'action': 'session_switched' if ok else 'session_result', 'name': name, 'error': '' if ok else f'Session "{name}" not found'}))

    async def _h_session_delete(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('name', '')
        ok = self.session_mgr.delete_session(name)
        await ws.send(json.dumps({'action': 'session_deleted' if ok else 'session_result', 'name': name, 'error': '' if ok else f'Session "{name}" not found'}))

    async def _h_session_run(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('session') or self.session_mgr.active_session
        command = msg.get('command', '')
        session = self.session_mgr.get_session(name)
        if not session:
            await ws.send(json.dumps({'action': 'session_result', 'error': f'Session "{name}" not found'}))
            return
        pid = await session.start_command(command, self._session_notify)
        await ws.send(json.dumps({'action': 'session_run_started', 'session': name, 'command': command, 'pid': pid}))

    async def _h_session_input(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('session') or self.session_mgr.active_session
        session = self.session_mgr.get_session(name)
        if session:
            await session.send_input(msg.get('data', ''))

    async def _h_session_kill(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('session') or self.session_mgr.active_session
        session = self.session_mgr.get_session(name)
        if session:
            await session.kill()
            await ws.send(json.dumps({'action': 'session_killed', 'session': name}))

    async def _h_session_history(self, ws: WS, msg: dict) -> None:
        if not self.session_mgr:
            return
        name = msg.get('session') or self.session_mgr.active_session
        lines = msg.get('lines', 100)
        session = self.session_mgr.get_session(name)
        if session:
            history = session.get_history(lines)
            await ws.send(json.dumps({'action': 'session_history', 'session': name, 'history': history}))

    # ── Phase 10: 2FA Management ─────────────────────────────

    async def _h_2fa_setup(self, ws: WS, _msg: dict) -> None:
        if not self.tfa:
            await ws.send(json.dumps({'action': '2fa_result', 'error': '2FA module not available'}))
            return
        result = self.tfa.setup()
        result['action'] = '2fa_setup_result'
        await ws.send(json.dumps(result))

    async def _h_2fa_status(self, ws: WS, _msg: dict) -> None:
        if not self.tfa:
            await ws.send(json.dumps({'action': '2fa_status_result', 'enabled': False}))
            return
        await ws.send(json.dumps({'action': '2fa_status_result', 'enabled': self.tfa.is_enabled}))

    async def _h_2fa_disable(self, ws: WS, msg: dict) -> None:
        if not self.tfa:
            return
        code = msg.get('code', '')
        if not code:
            await ws.send(json.dumps({'action': '2fa_result', 'error': '2FA code required to disable'}))
            return
        if self.tfa.verify(code):
            self.tfa.disable()
            self.log('🔓 2FA disabled', 'WARN')
            await ws.send(json.dumps({'action': '2fa_disabled', 'success': True}))
        else:
            self.log('🚫 2FA disable attempt with invalid code', 'WARN')
            await ws.send(json.dumps({'action': '2fa_result', 'error': 'Invalid 2FA code'}))

    # ── Phase 6: Port Forwarding ─────────────────────────────

    def _get_pf(self, ws: WS) -> PortForwardServer | None:
        if not HAS_PORT_FWD:
            return None
        if ws not in self.port_fwd:
            def send_fn(action: str, data: dict) -> None:
                asyncio.create_task(
                    ws.send(json.dumps({'action': action, **data}))
                )
            self.port_fwd[ws] = PortForwardServer(send_fn)
        return self.port_fwd[ws]

    async def _h_pf_open(self, ws: WS, msg: dict) -> None:
        pf = self._get_pf(ws)
        if not pf:
            await ws.send(json.dumps({'action': 'port_forward_error', 'error': 'Port forwarding not available'}))
            return

        remote_host = msg.get('remote_host', 'localhost')
        remote_port = int(msg.get('remote_port', 0))

        # Security: Only allow forwarding to localhost to prevent open relay / SSRF
        allowed_hosts = {'localhost', '127.0.0.1', '::1'}
        if remote_host not in allowed_hosts:
            await ws.send(json.dumps({
                'action': 'port_forward_error',
                'conn_id': msg.get('conn_id', ''),
                'error': f'Forbidden host: {remote_host}. Only localhost allowed.',
            }))
            self.log(f'🚫 Port forward blocked: {remote_host}:{remote_port}', 'WARN')
            return

        # Validate port range
        if not (1 <= remote_port <= 65535):
            await ws.send(json.dumps({
                'action': 'port_forward_error',
                'conn_id': msg.get('conn_id', ''),
                'error': f'Invalid port: {remote_port}',
            }))
            return

        await pf.handle_open(
            msg.get('conn_id', ''),
            remote_host,
            remote_port,
        )

    async def _h_pf_data(self, ws: WS, msg: dict) -> None:
        pf = self._get_pf(ws)
        if pf:
            await pf.handle_data(msg.get('conn_id', ''), msg.get('data', ''))

    async def _h_pf_close(self, ws: WS, msg: dict) -> None:
        pf = self._get_pf(ws)
        if pf:
            await pf.handle_close(msg.get('conn_id', ''))

    # ── Session Cleanup ────────────────────────────────────────

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(300)
            removed = self.auth.cleanup()
            if removed:
                self.log(f'🗑️ Cleaned {removed} expired sessions')

    # ── Graceful Shutdown ─────────────────────────────────────

    async def _shutdown(self) -> None:
        """Notify all clients before shutting down."""
        self.log('📢 Notifying clients of shutdown...')
        shutdown_msg = json.dumps({
            'action': 'server_shutdown',
            'message': 'Server is shutting down. You will be disconnected.',
        })
        for client_ws in list(self.connected_clients.keys()):
            try:
                await client_ws.send(shutdown_msg)
                await client_ws.close()
            except Exception:
                pass
        self.log('👋 All clients notified.')

    # ── Entry Point ──────────────────────────────────────────

    async def run(self) -> None:
        self.log(f'🚀 Tunnel Server on {self.host}:{self.port}')
        self.log(f'🔒 Auth: HMAC-SHA256 challenge-response')
        self.log(f'📺 Streaming shell enabled')
        self.log(f'🔄 Multi-client + auto-reconnect ready')
        if not HAS_PSUTIL:
            self.log('⚠️ psutil not installed — sysinfo will be limited', 'WARN')

        asyncio.create_task(self._cleanup_loop())

        async with ws_serve(
            self.handle_client,
            self.host,
            self.port,
            max_size=100 * 1024 * 1024,
            ping_interval=30,
            ping_timeout=10,
        ):
            await asyncio.Future()


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='Remote Access Tunnel — Server')
    parser.add_argument('--port', type=int, default=8765, help='WebSocket port (default: 8765)')
    parser.add_argument('--bind', default='0.0.0.0', help='Bind address (default: 0.0.0.0)')
    parser.add_argument('--secret', required=True, help='Secret key for authentication')
    parser.add_argument('--log', default=None, help='Log file path (optional)')
    parser.add_argument('--encrypt', action='store_true', help='Enable E2E encryption')
    args = parser.parse_args()

    server = TunnelServer(args.bind, args.port, args.secret, args.log, args.encrypt)

    try:
        asyncio.run(server.run())
    except KeyboardInterrupt:
        # Graceful shutdown — notify clients
        try:
            asyncio.run(server._shutdown())
        except Exception:
            pass
        print('\n👋 Server stopped.')


if __name__ == '__main__':
    main()
