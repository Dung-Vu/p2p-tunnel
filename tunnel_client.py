#!/usr/bin/env python3
"""
Remote Access Tunnel — Client
WebSocket client for secure remote machine control.

Usage:
    python tunnel_client.py --url ws://localhost:8765 --secret "your_secret_key"
    python tunnel_client.py --url wss://mobile.bonstu.site --secret "your_secret_key"
"""

import asyncio
import json
import hmac
import hashlib
import os
import sys
import base64
import argparse
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from websockets.asyncio.client import connect as ws_connect
    from websockets.exceptions import ConnectionClosed
except ImportError:
    print('❌ websockets not installed. Run: pip install websockets')
    sys.exit(1)

try:
    from port_forward import PortForwarder
    HAS_PORT_FWD = True
except ImportError:
    HAS_PORT_FWD = False

try:
    from crypto import TunnelCrypto
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False


# ─────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────

def log(msg: str) -> None:
    ts = datetime.now().strftime('%H:%M:%S')
    print(f'[{ts}] {msg}')


def fmt_size(b: int | float) -> str:
    for u in ('B', 'KB', 'MB', 'GB'):
        if b < 1024:
            return f'{b:.1f} {u}'
        b /= 1024
    return f'{b:.1f} TB'


def fmt_time(s: float) -> str:
    if s < 60:
        return f'{int(s)}s'
    if s < 3600:
        return f'{int(s // 60)}m {int(s % 60)}s'
    return f'{int(s // 3600)}h {int((s % 3600) // 60)}m'


# ─────────────────────────────────────────────────────────────
# Command History
# ─────────────────────────────────────────────────────────────

class CommandHistory:
    """Simple command history with file persistence."""

    def __init__(self, max_size: int = 500):
        self.entries: list[str] = []
        self.max_size = max_size
        self.history_file = os.path.join(
            os.path.expanduser('~'), '.tunnel_history',
        )
        self._load()

    def _load(self) -> None:
        try:
            if os.path.exists(self.history_file):
                with open(self.history_file, 'r', encoding='utf-8') as f:
                    self.entries = [
                        line.strip() for line in f.readlines()
                        if line.strip()
                    ][-self.max_size:]
        except OSError:
            pass

    def _save(self) -> None:
        try:
            with open(self.history_file, 'w', encoding='utf-8') as f:
                for entry in self.entries[-self.max_size:]:
                    f.write(entry + '\n')
        except OSError:
            pass

    def add(self, cmd: str) -> None:
        cmd = cmd.strip()
        if not cmd:
            return
        # Avoid consecutive duplicates
        if self.entries and self.entries[-1] == cmd:
            return
        self.entries.append(cmd)
        if len(self.entries) > self.max_size:
            self.entries = self.entries[-self.max_size:]
        self._save()

    def search(self, prefix: str) -> list[str]:
        return [e for e in reversed(self.entries) if e.startswith(prefix)][:10]


# ─────────────────────────────────────────────────────────────
# Tunnel Client
# ─────────────────────────────────────────────────────────────

class TunnelClient:
    def __init__(self, url: str, secret: str, auto_reconnect: bool = True):
        self.url = url
        self.secret = secret.encode('utf-8')
        self.token: str | None = None
        self.ws: Any = None
        self.remote_cwd = ''
        self.history = CommandHistory()
        self.in_stream = False
        self._stream_listener: asyncio.Task | None = None

        # Reconnect state
        self.auto_reconnect = auto_reconnect
        self.reconnect_count = 0
        self.max_reconnect_delay = 60
        self._should_exit = False

        # Port forwarder
        self.port_fwd: PortForwarder | None = None

        # E2E encryption (auto-detected from server)
        self.crypto: TunnelCrypto | None = None

    # ── Auth ─────────────────────────────────────────────────

    async def authenticate(self) -> bool:
        assert self.ws is not None

        raw = await self.ws.recv()
        msg = json.loads(raw)

        if msg.get('action') == 'auth_error':
            log(f'❌ {msg.get("message")}')
            return False

        if msg.get('action') != 'auth_challenge':
            log(f'❌ Unexpected: {msg.get("action")}')
            return False

        challenge = msg['challenge']
        response = hmac.new(
            self.secret, challenge.encode('utf-8'), hashlib.sha256,
        ).hexdigest()

        await self.ws.send(json.dumps({
            'action': 'auth_response',
            'response': response,
            'supports_crypto': HAS_CRYPTO,
        }))

        raw = await self.ws.recv()
        result = json.loads(raw)

        if result.get('action') == 'auth_success':
            self.token = result['token']
            log(f'✅ {result.get("message")}')

            # Setup E2E encryption if server provides it
            if result.get('encrypted') and HAS_CRYPTO:
                self.crypto = TunnelCrypto(self.secret.decode('utf-8'))
                self.crypto.set_salt(result['crypto_salt'])
                log(f'🔐 E2E encryption: {result.get("crypto_backend", self.crypto.backend)}')
            else:
                self.crypto = None

            return True

        log(f'❌ {result.get("message", "Auth failed")}')
        return False

    # ── Transport ────────────────────────────────────────────

    async def send(self, action: str, **kw: Any) -> None:
        assert self.ws is not None
        msg = {'action': action, 'token': self.token, **kw}
        if self.crypto:
            wrapped = self.crypto.wrap_message(msg)
            await self.ws.send(json.dumps(wrapped))
        else:
            await self.ws.send(json.dumps(msg))

    async def recv(self, timeout: float = 300) -> dict:
        assert self.ws is not None
        raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
        msg = json.loads(raw)
        if self.crypto and msg.get('action') == 'encrypted':
            return self.crypto.decrypt_json(msg['data'])
        return msg

    # ── Non-streaming Commands ───────────────────────────────

    async def cmd_shell(self, command: str) -> None:
        """Non-streaming shell: wait for full output."""
        await self.send('shell', command=command)
        r = await self.recv()

        if r.get('error'):
            print(f'❌ {r["error"]}')
            return

        out = r.get('stdout', '')
        err = r.get('stderr', '')
        code = r.get('returncode', -1)

        if out:
            print(out, end='')
        if err:
            print(f'\033[91m{err}\033[0m', end='')
        if code != 0:
            print(f'\n\033[93m[exit code: {code}]\033[0m')

    # ── Streaming Shell ──────────────────────────────────────

    async def cmd_stream(self, command: str) -> None:
        """Streaming shell: real-time output with stdin support."""
        await self.send('shell_stream', command=command)

        # Wait for stream_start
        r = await self.recv(timeout=30)
        if r.get('action') == 'stream_error':
            print(f'❌ {r.get("error")}')
            return

        if r.get('action') != 'stream_start':
            print(f'❌ Unexpected: {r.get("action")}')
            return

        pid = r.get('pid')
        print(f'\033[90m[PID {pid}] {command}\033[0m')
        print(f'\033[90m[Ctrl+C to stop | Type to send stdin]\033[0m')

        self.in_stream = True

        # Start tasks for reading output and user input
        output_task = asyncio.create_task(self._stream_read_output())
        input_task = asyncio.create_task(self._stream_read_input())

        # Wait for output task to finish (process ended) or input task cancelled
        done, pending = await asyncio.wait(
            [output_task, input_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        self.in_stream = False

        # Cancel remaining tasks
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Check results for exceptions
        for task in done:
            if task.exception():
                pass  # Silently handle

    async def _stream_read_output(self) -> None:
        """Read streaming output from server."""
        while self.in_stream:
            try:
                r = await self.recv(timeout=600)
                action = r.get('action', '')

                if action == 'stream_data':
                    data = r.get('data', '')
                    stream = r.get('stream', 'stdout')
                    if stream == 'stderr':
                        sys.stderr.write(f'\033[91m{data}\033[0m')
                        sys.stderr.flush()
                    else:
                        sys.stdout.write(data)
                        sys.stdout.flush()

                elif action == 'stream_end':
                    code = r.get('returncode', 0)
                    if code != 0:
                        print(f'\n\033[93m[exit code: {code}]\033[0m')
                    else:
                        print(f'\033[90m[done]\033[0m')
                    return

                elif action == 'stream_error':
                    print(f'\n❌ {r.get("error")}')
                    return

                elif action == 'shell_killed':
                    print(f'\n\033[93m[{r.get("message", "killed")}]\033[0m')
                    return

                elif action == 'server_shutdown':
                    print(f'\n\033[91m⚠️ {r.get("message", "Server shutting down")}\033[0m')
                    return

            except asyncio.TimeoutError:
                print('\n⏱️ Stream timeout')
                return
            except ConnectionClosed:
                print('\n❌ Connection lost')
                return

    async def _stream_read_input(self) -> None:
        """Read user input and send as stdin to remote process."""
        loop = asyncio.get_event_loop()
        while self.in_stream:
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not self.in_stream:
                    return
                if line:
                    await self.send('shell_input', data=line)
            except (EOFError, KeyboardInterrupt):
                # Ctrl+C → kill remote process
                await self.send('shell_kill', signal='terminate')
                return

    # ── File Commands ────────────────────────────────────────

    async def cmd_cd(self, path: str) -> None:
        await self.send('cd', path=path)
        r = await self.recv()
        if r.get('error'):
            print(f'❌ {r["error"]}')
        else:
            self.remote_cwd = r.get('cwd', '')
            print(f'📂 {self.remote_cwd}')

    async def cmd_ls(self, path: str = '.') -> None:
        await self.send('fs_list', path=path)
        r = await self.recv()

        if r.get('error'):
            print(f'❌ {r["error"]}')
            return

        entries = r.get('entries', [])
        print(f'\n 📂 {r.get("path")}  ({len(entries)} items)\n')
        print(f' {"Type":<6} {"Size":>10}  Name')
        print(f' {"─" * 6} {"─" * 10}  {"─" * 30}')

        for e in entries:
            icon = '📁' if e['is_dir'] else '📄'
            size = '' if e['is_dir'] else fmt_size(e['size'])
            warn = ' ⚠️' if e.get('error') else ''
            print(f' {icon}    {size:>10}  {e["name"]}{warn}')
        print()

    async def cmd_download(self, remote: str, local: str | None = None) -> None:
        if not local:
            local = os.path.basename(remote)

        await self.send('fs_read', path=remote)
        meta = await self.recv()

        if meta.get('error'):
            print(f'❌ {meta["error"]}')
            return

        if meta.get('action') != 'fs_read_start':
            print(f'❌ Unexpected: {meta.get("action")}')
            return

        total = meta['size']
        chunks = meta['total_chunks']
        print(f'📥 Downloading: {meta["filename"]} ({fmt_size(total)})')

        received = 0
        with open(local, 'wb') as f:
            for _ in range(chunks):
                c = await self.recv()
                if c.get('action') != 'fs_read_chunk':
                    print(f'\n❌ Unexpected: {c.get("action")}')
                    return
                data = base64.b64decode(c['data'])
                f.write(data)
                received += len(data)
                pct = received / total * 100 if total else 100
                sys.stdout.write(f'\r  ▓ {pct:.1f}% ({fmt_size(received)} / {fmt_size(total)})')
                sys.stdout.flush()

        print()
        await self.recv()  # fs_read_done
        print(f'✅ Saved: {local} ({fmt_size(received)})')

    async def cmd_upload(self, local: str, remote: str) -> None:
        if not os.path.isfile(local):
            print(f'❌ Local file not found: {local}')
            return

        size = os.path.getsize(local)
        print(f'📤 Uploading: {local} ({fmt_size(size)})')

        with open(local, 'rb') as f:
            data = f.read()

        await self.send('fs_write', path=remote, data=base64.b64encode(data).decode('ascii'))
        r = await self.recv()

        if r.get('error'):
            print(f'❌ {r["error"]}')
        elif r.get('success'):
            print(f'✅ Uploaded: {r.get("path")} ({fmt_size(r.get("size", 0))})')

    async def cmd_rm(self, path: str) -> None:
        await self.send('fs_delete', path=path)
        r = await self.recv()
        if r.get('error'):
            print(f'❌ {r["error"]}')
        elif r.get('success'):
            print(f'✅ Deleted: {r.get("path")}')

    async def cmd_mkdir(self, path: str) -> None:
        await self.send('fs_mkdir', path=path)
        r = await self.recv()
        if r.get('error'):
            print(f'❌ {r["error"]}')
        elif r.get('success'):
            print(f'✅ Created: {r.get("path")}')

    async def cmd_sysinfo(self) -> None:
        await self.send('sysinfo')
        i = await self.recv()

        print()
        print(' ╔══════════════════════════════════════╗')
        print(' ║       🖥️  Remote System Info          ║')
        print(' ╠══════════════════════════════════════╣')
        print(f' ║  Hostname : {i.get("hostname","?"):>24} ║')
        print(f' ║  OS       : {i.get("os","?"):>24} ║')
        print(f' ║  Arch     : {i.get("arch","?"):>24} ║')
        print(f' ║  Python   : {i.get("python","?"):>24} ║')

        if i.get('cpu_percent') is not None:
            print(' ╠══════════════════════════════════════╣')
            print(f' ║  CPU      : {i["cpu_percent"]:>22.1f}% ║')
            print(f' ║  Cores    : {i.get("cpu_count","?"):>24} ║')
            mem_str = f'{fmt_size(i["memory_used"])} / {fmt_size(i["memory_total"])}'
            print(f' ║  RAM      : {mem_str:>24} ║')
            print(f' ║  RAM %    : {i["memory_percent"]:>22.1f}% ║')
            disk_str = f'{fmt_size(i["disk_used"])} / {fmt_size(i["disk_total"])}'
            print(f' ║  Disk     : {disk_str:>24} ║')
            print(f' ║  Disk %   : {i["disk_percent"]:>22.1f}% ║')
            if i.get('uptime'):
                print(f' ║  Uptime   : {fmt_time(i["uptime"]):>24} ║')

        print(' ╚══════════════════════════════════════╝')
        print()

    async def cmd_clients(self) -> None:
        await self.send('clients')
        r = await self.recv()

        clients = r.get('clients', [])
        print(f'\n 👥 Connected clients: {r.get("count", 0)}\n')
        for c in clients:
            you = ' ← YOU' if c.get('is_you') else ''
            proc = ' [running process]' if c.get('has_process') else ''
            print(f'   {c["ip"]:>15}  connected: {c["connected_since"]:>8}  active: {c["last_active"]:>8}{proc}{you}')
        print()

    # ── Phase 8: Screenshot + Processes ───────────────────

    async def cmd_screenshot(self) -> None:
        print('📸 Taking screenshot...')
        await self.send('screenshot')
        r = await self.recv(timeout=30)
        if r.get('error'):
            print(f'❌ {r["error"]}')
        elif r.get('success'):
            # Save to file
            data = base64.b64decode(r['data'])
            fname = f'screenshot_{datetime.now().strftime("%H%M%S")}.png'
            with open(fname, 'wb') as f:
                f.write(data)
            print(f'✅ Saved: {fname} ({fmt_size(len(data))})')

    async def cmd_processes(self, sort_by: str = 'cpu') -> None:
        await self.send('processes', sort=sort_by)
        r = await self.recv(timeout=15)
        if r.get('error'):
            print(f'❌ {r["error"]}')
            return
        procs = r.get('processes', [])
        print(f'\n 🖥️ Processes ({r.get("count", 0)})  [sorted by {sort_by}]\n')
        print(f'   {"PID":>7}  {"CPU%":>6}  {"Memory":>10}  Name')
        print(f'   {"─"*7}  {"─"*6}  {"─"*10}  {"─"*25}')
        for p in procs[:30]:
            mem = fmt_size(p.get('memory', 0))
            print(f'   {p.get("pid",0):>7}  {p.get("cpu",0):>5.1f}%  {mem:>10}  {p.get("name","?")}')
        if len(procs) > 30:
            print(f'   ... and {len(procs)-30} more')
        print()

    async def cmd_kill_remote(self, pid: str) -> None:
        await self.send('kill_process', pid=int(pid))
        r = await self.recv()
        if r.get('success'):
            print(f'✅ Killed PID {pid}')
        else:
            print(f'❌ {r.get("error", "Failed")}')

    # ── Phase 9: Clipboard ──────────────────────────────

    async def cmd_clip_get(self) -> None:
        await self.send('clipboard_get')
        r = await self.recv()
        if r.get('error'):
            print(f'❌ {r["error"]}')
        else:
            text = r.get('text', '')
            print(f'📋 Clipboard ({len(text)} chars):')
            print(text[:500])
            if len(text) > 500:
                print(f'... ({len(text)-500} more chars)')

    async def cmd_clip_set(self, text: str) -> None:
        await self.send('clipboard_set', text=text)
        r = await self.recv()
        if r.get('success'):
            print(f'✅ Clipboard set ({len(text)} chars)')
        else:
            print(f'❌ {r.get("error", "Failed")}')

    # ── Phase 7: Session Commands ─────────────────────────

    async def cmd_session(self, subcmd: str, args: str) -> None:
        if subcmd == 'new':
            name = args or f'session-{int(datetime.now().timestamp()) % 10000}'
            await self.send('session_create', name=name)
            r = await self.recv()
            if r.get('action') == 'session_created':
                print(f'✅ Session "{r["name"]}" created')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        elif subcmd == 'list' or subcmd == 'ls':
            await self.send('session_list')
            r = await self.recv()
            sessions = r.get('sessions', [])
            active = r.get('active', '')
            print(f'\n 💻 Sessions ({len(sessions)})\n')
            for s in sessions:
                marker = ' ← active' if s.get('is_active') else ''
                running = ' [running]' if s.get('is_running') else ''
                print(f'   {s["name"]:>15}{running}{marker}')
            print()
        elif subcmd == 'switch':
            if not args:
                print('Usage: session switch <name>')
                return
            await self.send('session_switch', name=args)
            r = await self.recv()
            if r.get('action') == 'session_switched':
                print(f'✅ Switched to "{args}"')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        elif subcmd == 'delete' or subcmd == 'rm':
            if not args:
                print('Usage: session delete <name>')
                return
            await self.send('session_delete', name=args)
            r = await self.recv()
            if r.get('action') == 'session_deleted':
                print(f'✅ Session "{args}" deleted')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        elif subcmd == 'run':
            if not args:
                print('Usage: session run <command>')
                return
            await self.send('session_run', command=args)
            r = await self.recv()
            if r.get('action') == 'session_run_started':
                print(f'✅ Running in "{r.get("session")}" (PID {r.get("pid")})')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        else:
            print('Usage: session <new|list|switch|delete|run> [args]')

    # ── Phase 6: Port Forward Commands ────────────────────

    async def cmd_forward(self, spec: str) -> None:
        if not HAS_PORT_FWD:
            print('❌ port_forward module not available')
            return
        # Parse: local_port:remote_host:remote_port
        parts = spec.split(':')
        if len(parts) < 2:
            print('Usage: forward <local_port>:<remote_host>:<remote_port>')
            print('   Ex: forward 3000:localhost:3000')
            return
        local_port = int(parts[0])
        remote_host = parts[1] if len(parts) > 2 else 'localhost'
        remote_port = int(parts[-1])

        if not self.port_fwd:
            self.port_fwd = PortForwarder(self.send)

        ok = await self.port_fwd.start_forward(local_port, remote_host, remote_port)
        if ok:
            print(f'✅ Forwarding localhost:{local_port} → {remote_host}:{remote_port}')
        else:
            print(f'❌ Port {local_port} already forwarded')

    async def cmd_unforward(self, port: str) -> None:
        if not self.port_fwd:
            print('❌ No active forwards')
            return
        ok = await self.port_fwd.stop_forward(int(port))
        if ok:
            print(f'✅ Stopped forwarding port {port}')
        else:
            print(f'❌ Port {port} not forwarded')

    async def cmd_forwards(self) -> None:
        if not self.port_fwd or not self.port_fwd.forwards:
            print('💭 No active forwards')
            return
        fwds = self.port_fwd.list_forwards()
        print(f'\n 🔀 Active forwards ({len(fwds)})\n')
        for f in fwds:
            print(f'   :{f["local_port"]} → {f["remote_host"]}:{f["remote_port"]}  [{f["connections"]} conns]')
        print()

    # ── Phase 10: 2FA Commands ────────────────────────────

    async def cmd_2fa(self, subcmd: str) -> None:
        if subcmd == 'setup':
            await self.send('2fa_setup')
            r = await self.recv()
            if r.get('action') == '2fa_setup_result':
                print(f'\n 🔐 2FA Setup')
                print(f'   Secret: {r.get("secret")}')
                print(f'   URI:    {r.get("uri")}')
                print(f'   Backup codes:')
                for code in r.get('backup_codes', []):
                    print(f'     • {code}')
                print(f'\n   Scan the URI with Google Authenticator or similar app.')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        elif subcmd == 'status':
            await self.send('2fa_status')
            r = await self.recv()
            enabled = r.get('enabled', False)
            print(f'🔐 2FA: {"✅ Enabled" if enabled else "❌ Disabled"}')
        elif subcmd == 'disable':
            code = input('Enter 2FA code to disable: ').strip()
            await self.send('2fa_disable', code=code)
            r = await self.recv()
            if r.get('success'):
                print('✅ 2FA disabled')
            else:
                print(f'❌ {r.get("error", "Failed")}')
        else:
            print('Usage: 2fa <setup|status|disable>')

    # ── Help ─────────────────────────────────────────────────

    @staticmethod
    def print_help() -> None:
        print('''
 ╔═══════════════════════════════════════════════════════╗
 ║          🔧 Remote Access Tunnel — Commands           ║
 ╠═══════════════════════════════════════════════════════╣
 ║                                                       ║
 ║  SHELL                                                ║
 ║    !<cmd>           Run and stream output (real-time)  ║
 ║    shell <cmd>      Run and wait for full output       ║
 ║    kill             Kill running remote process        ║
 ║                                                       ║
 ║  FILE SYSTEM                                          ║
 ║    ls [path]        List remote directory              ║
 ║    cd <path>        Change remote working directory    ║
 ║    download <r> [l] Download remote → local            ║
 ║    upload <l> <r>   Upload local → remote              ║
 ║    rm <path>        Delete remote file/dir             ║
 ║    mkdir <path>     Create remote directory            ║
 ║                                                       ║
 ║  MONITOR                                              ║
 ║    sysinfo          Remote system information          ║
 ║    ps [sort]        Process list (cpu/memory/name)     ║
 ║    pkill <pid>      Kill remote process by PID         ║
 ║    screenshot       Take remote screenshot             ║
 ║    clip             Get remote clipboard               ║
 ║    clip set <text>  Set remote clipboard               ║
 ║                                                       ║
 ║  SESSIONS                                             ║
 ║    session new [n]  Create named session               ║
 ║    session list     List sessions                      ║
 ║    session switch n Switch active session              ║
 ║    session run cmd  Run command in session             ║
 ║    session delete n Delete session                     ║
 ║                                                       ║
 ║  NETWORK                                              ║
 ║    forward l:h:r    Port forward (local:host:remote)   ║
 ║    unforward <port> Stop forwarding                    ║
 ║    forwards         List active forwards               ║
 ║    clients          Show connected clients             ║
 ║    ping             Measure latency to server          ║
 ║                                                       ║
 ║  SECURITY                                             ║
 ║    2fa setup        Enable 2FA (TOTP)                  ║
 ║    2fa status       Check 2FA status                   ║
 ║    2fa disable      Disable 2FA                        ║
 ║                                                       ║
 ║  OTHER                                                ║
 ║    history          Show command history               ║
 ║    reconnect        Force reconnect to server          ║
 ║    help             Show this help                     ║
 ║    exit             Disconnect                         ║
 ║                                                       ║
 ╚═══════════════════════════════════════════════════════╝
''')

    # ── Interactive Loop ─────────────────────────────────────

    async def interactive(self) -> str:
        """Interactive loop. Returns 'reconnect' or 'exit'."""
        if self.reconnect_count == 0:
            self.print_help()

        loop = asyncio.get_event_loop()

        while True:
            try:
                prompt = f'\033[96m{self.remote_cwd}\033[0m > ' if self.remote_cwd else '> '
                cmd = await loop.run_in_executor(None, lambda: input(prompt).strip())

                if not cmd:
                    continue

                self.history.add(cmd)

                parts = cmd.split(' ', 1)
                action = parts[0].lower()
                args = parts[1].strip() if len(parts) > 1 else ''

                # ── Streaming shell (!command) ───────────────
                if cmd.startswith('!'):
                    shell_cmd = cmd[1:].strip()
                    if shell_cmd:
                        await self.cmd_stream(shell_cmd)

                # ── Non-streaming shell ──────────────────────
                elif action == 'shell':
                    if not args:
                        print('Usage: shell <command>')
                    else:
                        await self.cmd_shell(args)

                # ── Kill process ─────────────────────────────
                elif action == 'kill':
                    await self.send('shell_kill', signal='terminate')
                    r = await self.recv(timeout=5)
                    print(f'🔪 {r.get("message", "done")}')

                # ── File system ──────────────────────────────
                elif action == 'ls':
                    await self.cmd_ls(args or '.')

                elif action == 'cd':
                    if not args:
                        print('Usage: cd <path>')
                    else:
                        await self.cmd_cd(args)

                elif action == 'download':
                    dl = args.split(' ', 1)
                    if not dl[0]:
                        print('Usage: download <remote_path> [local_path]')
                    else:
                        await self.cmd_download(dl[0], dl[1] if len(dl) > 1 else None)

                elif action == 'upload':
                    ul = args.split(' ', 1)
                    if len(ul) < 2:
                        print('Usage: upload <local_path> <remote_path>')
                    else:
                        await self.cmd_upload(ul[0], ul[1])

                elif action == 'rm':
                    if not args:
                        print('Usage: rm <path>')
                    else:
                        await self.cmd_rm(args)

                elif action == 'mkdir':
                    if not args:
                        print('Usage: mkdir <path>')
                    else:
                        await self.cmd_mkdir(args)

                # ── Info ─────────────────────────────────────
                elif action == 'sysinfo':
                    await self.cmd_sysinfo()

                elif action == 'clients':
                    await self.cmd_clients()

                # ── Phase 8: Monitor ──────────────────────
                elif action == 'screenshot':
                    await self.cmd_screenshot()

                elif action == 'ps':
                    await self.cmd_processes(args or 'cpu')

                elif action == 'pkill':
                    if not args:
                        print('Usage: pkill <pid>')
                    else:
                        await self.cmd_kill_remote(args)

                # ── Phase 9: Clipboard ────────────────────
                elif action == 'clip':
                    if args.startswith('set '):
                        await self.cmd_clip_set(args[4:].strip())
                    else:
                        await self.cmd_clip_get()

                # ── Phase 7: Sessions ─────────────────────
                elif action == 'session':
                    sub_parts = args.split(' ', 1)
                    await self.cmd_session(sub_parts[0] if sub_parts else '', sub_parts[1].strip() if len(sub_parts) > 1 else '')

                # ── Phase 6: Port Forward ──────────────────
                elif action == 'forward':
                    if not args:
                        print('Usage: forward <local_port>:<remote_host>:<remote_port>')
                    else:
                        await self.cmd_forward(args)

                elif action == 'unforward':
                    if not args:
                        print('Usage: unforward <port>')
                    else:
                        await self.cmd_unforward(args)

                elif action == 'forwards':
                    await self.cmd_forwards()

                # ── Phase 10: 2FA ─────────────────────────
                elif action == '2fa':
                    await self.cmd_2fa(args or 'status')

                elif action == 'ping':
                    t0 = asyncio.get_event_loop().time()
                    await self.send('ping')
                    r = await self.recv()
                    ms = (asyncio.get_event_loop().time() - t0) * 1000
                    print(f'🏓 Pong! {ms:.1f}ms — Server: {r.get("server_time", "?")}')

                elif action == 'history':
                    if not self.history.entries:
                        print('📭 No history')
                    else:
                        recent = self.history.entries[-20:]
                        for idx, entry in enumerate(recent, 1):
                            print(f'  {idx:>3}  {entry}')

                elif action == 'reconnect':
                    print('🔄 Reconnecting...')
                    return 'reconnect'

                elif action in ('help', '?'):
                    self.print_help()

                elif action in ('exit', 'quit', 'q'):
                    print('👋 Disconnecting...')
                    self._should_exit = True
                    break

                # ── Unknown → stream as shell command ────────
                else:
                    await self.cmd_stream(cmd)

            except KeyboardInterrupt:
                # Ctrl+C while not streaming → try to kill remote process
                print()
                try:
                    await self.send('shell_kill', signal='terminate')
                    r = await asyncio.wait_for(self.recv(), timeout=3)
                except Exception:
                    pass
                continue

            except EOFError:
                print('\n👋 Bye!')
                self._should_exit = True
                break
            except ConnectionClosed:
                print('\n❌ Connection lost!')
                return 'reconnect'
            except asyncio.TimeoutError:
                print('\n⏱️ Request timed out')
            except Exception as e:
                if 'ConnectionClosed' in type(e).__name__ or 'closed' in str(e).lower():
                    print('\n❌ Connection lost!')
                    return 'reconnect'
                print(f'\n❌ Error: {e}')
        return 'exit'

    # ── Connect ──────────────────────────────────────────────

    async def _do_connect(self) -> bool:
        """Single connection attempt. Returns True if connected + authed."""
        try:
            self.ws = await ws_connect(
                self.url,
                max_size=100 * 1024 * 1024,
                ping_interval=30,
                ping_timeout=10,
            )
        except Exception as e:
            log(f'❌ Connection failed: {e}')
            return False

        log('📡 Connected — authenticating...')

        if not await self.authenticate():
            return False

        # Get remote info
        await self.send('sysinfo')
        info = await self.recv()
        self.remote_cwd = info.get('cwd', '')

        log(f'🖥️  Remote: {info.get("hostname", "?")} ({info.get("os", "?")})')
        log(f'📂 CWD: {self.remote_cwd}')
        return True

    async def connect(self) -> None:
        """Connect with auto-reconnect support."""
        while not self._should_exit:
            reconnect_msg = f' (reconnect #{self.reconnect_count})' if self.reconnect_count > 0 else ''
            log(f'🔗 Connecting to {self.url} ...{reconnect_msg}')

            if await self._do_connect():
                self.reconnect_count = 0  # reset on success
                result = await self.interactive()

                # Close websocket gracefully
                try:
                    if self.ws:
                        await self.ws.close()
                except Exception:
                    pass

                if result == 'reconnect' and self.auto_reconnect:
                    self.reconnect_count += 1
                    log('🔄 Reconnecting immediately...')
                    continue
                else:
                    break
            else:
                # Connection or auth failed
                if not self.auto_reconnect:
                    break

                self.reconnect_count += 1
                delay = min(2 ** min(self.reconnect_count, 6), self.max_reconnect_delay)
                log(f'⏳ Retry in {delay}s (attempt #{self.reconnect_count})...')

                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    break


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='Remote Access Tunnel — Client')
    parser.add_argument('--url', required=True,
                        help='Server URL (ws://host:port or wss://domain)')
    parser.add_argument('--secret', required=True,
                        help='Secret key for authentication')
    args = parser.parse_args()

    client = TunnelClient(args.url, args.secret)

    try:
        asyncio.run(client.connect())
    except KeyboardInterrupt:
        print('\n👋 Bye!')


if __name__ == '__main__':
    main()
