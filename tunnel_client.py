#!/usr/bin/env python3
"""
Remote Access Tunnel — Client
WebSocket client for secure remote machine control.

Usage:
    python tunnel_client.py --url ws://localhost:9000 --secret "your_secret_key"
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

try:
    import websockets
except ImportError:
    print('❌ websockets not installed. Run: pip install websockets')
    sys.exit(1)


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
# Tunnel Client
# ─────────────────────────────────────────────────────────────

class TunnelClient:
    def __init__(self, url: str, secret: str):
        self.url = url
        self.secret = secret.encode('utf-8')
        self.token: str | None = None
        self.ws: websockets.WebSocketClientProtocol | None = None
        self.remote_cwd = ''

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
        }))

        raw = await self.ws.recv()
        result = json.loads(raw)

        if result.get('action') == 'auth_success':
            self.token = result['token']
            log(f'✅ {result.get("message")}')
            return True

        log(f'❌ {result.get("message", "Auth failed")}')
        return False

    # ── Transport ────────────────────────────────────────────

    async def send(self, action: str, **kw) -> None:
        assert self.ws is not None
        await self.ws.send(json.dumps({'action': action, 'token': self.token, **kw}))

    async def recv(self, timeout: float = 300) -> dict:
        assert self.ws is not None
        raw = await asyncio.wait_for(self.ws.recv(), timeout=timeout)
        return json.loads(raw)

    # ── Commands ─────────────────────────────────────────────

    async def cmd_shell(self, command: str) -> None:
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

    # ── Help ─────────────────────────────────────────────────

    @staticmethod
    def print_help() -> None:
        print('''
 ╔═══════════════════════════════════════════════════════╗
 ║          🔧 Remote Access Tunnel — Commands           ║
 ╠═══════════════════════════════════════════════════════╣
 ║                                                       ║
 ║  SHELL                                                ║
 ║    !<cmd>           Run shell command on remote        ║
 ║    shell <cmd>      Same as above                     ║
 ║                                                       ║
 ║  FILE SYSTEM                                          ║
 ║    ls [path]        List remote directory              ║
 ║    cd <path>        Change remote working directory    ║
 ║    download <r> [l] Download remote → local            ║
 ║    upload <l> <r>   Upload local → remote              ║
 ║    rm <path>        Delete remote file/dir             ║
 ║    mkdir <path>     Create remote directory            ║
 ║                                                       ║
 ║  INFO                                                 ║
 ║    sysinfo          Remote system information          ║
 ║    ping             Measure latency to server          ║
 ║    help             Show this help                     ║
 ║    exit             Disconnect                         ║
 ║                                                       ║
 ╚═══════════════════════════════════════════════════════╝
''')

    # ── Interactive Loop ─────────────────────────────────────

    async def interactive(self) -> None:
        self.print_help()

        loop = asyncio.get_event_loop()

        while True:
            try:
                prompt = f'\033[96m{self.remote_cwd}\033[0m > ' if self.remote_cwd else '> '
                cmd = await loop.run_in_executor(None, lambda: input(prompt).strip())

                if not cmd:
                    continue

                parts = cmd.split(' ', 1)
                action = parts[0].lower()
                args = parts[1].strip() if len(parts) > 1 else ''

                if cmd.startswith('!'):
                    await self.cmd_shell(cmd[1:])

                elif action == 'shell':
                    if not args:
                        print('Usage: shell <command>')
                    else:
                        await self.cmd_shell(args)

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

                elif action == 'sysinfo':
                    await self.cmd_sysinfo()

                elif action == 'ping':
                    t0 = asyncio.get_event_loop().time()
                    await self.send('ping')
                    r = await self.recv()
                    ms = (asyncio.get_event_loop().time() - t0) * 1000
                    print(f'🏓 Pong! {ms:.1f}ms — Server: {r.get("server_time", "?")}')

                elif action in ('help', '?'):
                    self.print_help()

                elif action in ('exit', 'quit', 'q'):
                    print('👋 Disconnecting...')
                    break

                else:
                    # Treat unknown commands as shell commands for convenience
                    await self.cmd_shell(cmd)

            except (KeyboardInterrupt, EOFError):
                print('\n👋 Bye!')
                break
            except websockets.ConnectionClosed:
                print('\n❌ Connection lost!')
                break
            except asyncio.TimeoutError:
                print('\n⏱️ Request timed out')
            except Exception as e:
                print(f'\n❌ Error: {e}')

    # ── Connect ──────────────────────────────────────────────

    async def connect(self) -> None:
        log(f'🔗 Connecting to {self.url} ...')

        try:
            self.ws = await websockets.connect(
                self.url,
                max_size=100 * 1024 * 1024,
                ping_interval=30,
                ping_timeout=10,
            )
        except Exception as e:
            log(f'❌ Connection failed: {e}')
            return

        log('📡 Connected — authenticating...')

        if not await self.authenticate():
            return

        # Get remote info
        await self.send('sysinfo')
        info = await self.recv()
        self.remote_cwd = info.get('cwd', '')

        log(f'🖥️  Remote: {info.get("hostname", "?")} ({info.get("os", "?")})')
        log(f'📂 CWD: {self.remote_cwd}')

        await self.interactive()
        await self.ws.close()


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
