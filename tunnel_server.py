#!/usr/bin/env python3
"""
Remote Access Tunnel — Server
WebSocket server for secure remote machine control.
Compatible with Cloudflare Tunnel (HTTP/WSS).

Usage:
    python tunnel_server.py --port 9000 --secret "your_secret_key"
    python tunnel_server.py --port 9000 --secret "your_secret_key" --log server.log
"""

import asyncio
import json
import time
import hmac
import hashlib
import os
import sys
import subprocess
import base64
import platform
import argparse
import shutil
from datetime import datetime
from pathlib import Path

try:
    import websockets
except ImportError:
    print('❌ websockets not installed. Run: pip install websockets')
    sys.exit(1)

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False


# ─────────────────────────────────────────────────────────────
# Authentication Manager
# ─────────────────────────────────────────────────────────────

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

    def validate_token(self, token: str) -> bool:
        session = self.sessions.get(token)
        if not session:
            return False
        if time.time() - session['created'] > self.TOKEN_TTL:
            del self.sessions[token]
            return False
        session['last_active'] = time.time()
        return True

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
    def __init__(self, host: str, port: int, secret: str, log_file: str | None = None):
        self.host = host
        self.port = port
        self.auth = AuthManager(secret)
        self.log_file = log_file

        # Per-connection state
        self.working_dirs: dict[websockets.WebSocketServerProtocol, str] = {}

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

    async def authenticate(self, ws: websockets.WebSocketServerProtocol) -> str | None:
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
                await ws.send(json.dumps({
                    'action': 'auth_success',
                    'token': token,
                    'message': 'Authenticated successfully',
                }))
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

    async def handle_client(self, ws: websockets.WebSocketServerProtocol) -> None:
        ip = ws.remote_address[0] if ws.remote_address else 'unknown'
        self.log(f'📡 Connection from {ip}')

        token = await self.authenticate(ws)
        if not token:
            return

        self.working_dirs[ws] = os.getcwd()

        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                    if not self.auth.validate_token(msg.get('token', '')):
                        await ws.send(json.dumps({
                            'action': 'error',
                            'message': 'Session expired. Reconnect required.',
                        }))
                        break

                    action = msg.get('action', '')
                    await self._dispatch(ws, action, msg, ip)

                except json.JSONDecodeError:
                    await ws.send(json.dumps({
                        'action': 'error',
                        'message': 'Invalid JSON',
                    }))

        except websockets.ConnectionClosed:
            pass
        finally:
            self.working_dirs.pop(ws, None)
            self.log(f'📴 Disconnected — {ip}')

    # ── Action Dispatcher ────────────────────────────────────

    async def _dispatch(self, ws: websockets.WebSocketServerProtocol,
                        action: str, msg: dict, ip: str) -> None:
        handlers: dict[str, callable] = {
            'ping':      self._h_ping,
            'shell':     self._h_shell,
            'cd':        self._h_cd,
            'fs_list':   self._h_fs_list,
            'fs_read':   self._h_fs_read,
            'fs_write':  self._h_fs_write,
            'fs_delete': self._h_fs_delete,
            'fs_mkdir':  self._h_fs_mkdir,
            'sysinfo':   self._h_sysinfo,
        }

        handler = handlers.get(action)
        if handler:
            detail = msg.get('command', msg.get('path', ''))
            self.log(f'⚡ [{ip}] {action} {detail}')
            try:
                await handler(ws, msg)
            except Exception as e:
                self.log(f'💥 Handler error ({action}): {e}', 'ERROR')
                await ws.send(json.dumps({
                    'action': 'error',
                    'message': f'Server error: {e}',
                }))
        else:
            await ws.send(json.dumps({
                'action': 'error',
                'message': f'Unknown action: {action}',
            }))

    # ── Helpers ───────────────────────────────────────────────

    def _cwd(self, ws: websockets.WebSocketServerProtocol) -> str:
        return self.working_dirs.get(ws, os.getcwd())

    def _resolve(self, ws: websockets.WebSocketServerProtocol, path: str) -> str:
        return os.path.normpath(os.path.join(self._cwd(ws), path))

    # ── Handlers ──────────────────────────────────────────────

    async def _h_ping(self, ws: websockets.WebSocketServerProtocol, _msg: dict) -> None:
        await ws.send(json.dumps({
            'action': 'pong',
            'timestamp': time.time(),
            'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        }))

    async def _h_shell(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
        command = msg.get('command', '')
        if not command:
            await ws.send(json.dumps({'action': 'shell_result', 'error': 'No command'}))
            return

        cwd = self._cwd(ws)
        timeout = min(msg.get('timeout', 300), 600)  # max 10 min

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

    async def _h_cd(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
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

    async def _h_fs_list(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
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

    async def _h_fs_read(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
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
            await ws.send(json.dumps({
                'action': 'fs_read_result',
                'error': str(e),
            }))

    async def _h_fs_write(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
        path = msg.get('path', '')
        data_b64 = msg.get('data', '')

        if not path:
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': 'No path provided',
            }))
            return

        full_path = self._resolve(ws, path)

        try:
            parent = os.path.dirname(full_path)
            if parent:
                os.makedirs(parent, exist_ok=True)

            data = base64.b64decode(data_b64)
            with open(full_path, 'wb') as f:
                f.write(data)

            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'path': full_path,
                'size': len(data),
                'success': True,
            }))
        except Exception as e:
            await ws.send(json.dumps({
                'action': 'fs_write_result',
                'error': str(e),
            }))

    async def _h_fs_delete(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
        path = msg.get('path', '')
        if not path:
            await ws.send(json.dumps({
                'action': 'fs_delete_result',
                'error': 'No path provided',
            }))
            return

        full_path = self._resolve(ws, path)

        try:
            if os.path.isfile(full_path):
                os.remove(full_path)
            elif os.path.isdir(full_path):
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

    async def _h_fs_mkdir(self, ws: websockets.WebSocketServerProtocol, msg: dict) -> None:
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

    async def _h_sysinfo(self, ws: websockets.WebSocketServerProtocol, _msg: dict) -> None:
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

            # Disk: use system drive on Windows, / on Unix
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

    # ── Session Cleanup ──────────────────────────────────────

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(300)  # every 5 min
            removed = self.auth.cleanup()
            if removed:
                self.log(f'🗑️ Cleaned {removed} expired sessions')

    # ── Entry Point ──────────────────────────────────────────

    async def run(self) -> None:
        self.log(f'🚀 Tunnel Server on {self.host}:{self.port}')
        self.log(f'🔒 Auth: HMAC-SHA256 challenge-response')
        if not HAS_PSUTIL:
            self.log('⚠️ psutil not installed — sysinfo will be limited', 'WARN')

        asyncio.create_task(self._cleanup_loop())

        async with websockets.serve(
            self.handle_client,
            self.host,
            self.port,
            max_size=100 * 1024 * 1024,  # 100 MB
            ping_interval=30,
            ping_timeout=10,
        ):
            await asyncio.Future()  # run forever


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='Remote Access Tunnel — Server')
    parser.add_argument('--port', type=int, default=9000, help='WebSocket port (default: 9000)')
    parser.add_argument('--bind', default='0.0.0.0', help='Bind address (default: 0.0.0.0)')
    parser.add_argument('--secret', required=True, help='Secret key for authentication')
    parser.add_argument('--log', default=None, help='Log file path (optional)')
    args = parser.parse_args()

    server = TunnelServer(args.bind, args.port, args.secret, args.log)

    try:
        asyncio.run(server.run())
    except KeyboardInterrupt:
        print('\n👋 Server stopped.')


if __name__ == '__main__':
    main()
