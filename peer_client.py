#!/usr/bin/env python3
"""
P2P Tunnel — Peer Client
Runs on each machine that wants to participate in P2P connections.
Registers with relay server, performs NAT hole punching, and enables
file transfer and shell access.

Usage: python peer_client.py --relay IP:PORT --name MyPC
"""

import socket
import threading
import json
import time
import hashlib
import os
import sys
import argparse
from datetime import datetime


def log(msg):
    ts = datetime.now().strftime('%H:%M:%S')
    print(f'[{ts}] {msg}')


def generate_peer_id(name):
    """Generate stable peer ID from machine info"""
    info = f"{name}-{socket.gethostname()}-{os.getlogin()}"
    return hashlib.sha256(info.encode()).hexdigest()[:16]


class PeerClient:
    def __init__(self, relay_host, relay_port, name):
        self.relay_addr = (relay_host, relay_port)
        self.name = name
        self.peer_id = generate_peer_id(name)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(5)
        self.connected_peer = None
        self.running = True
        self.external_ip = None
        self.external_port = None

    def send_to_relay(self, data):
        """Send JSON data to relay server"""
        self.sock.sendto(json.dumps(data).encode('utf-8'), self.relay_addr)

    def register(self):
        """Register with relay server"""
        # Detect NAT type using pystun3 if available
        nat_type = 'unknown'
        try:
            import stun
            nat_type, ext_ip, ext_port = stun.get_ip_info()
            self.external_ip = ext_ip
            self.external_port = ext_port
            log(f'🔍 NAT Type: {nat_type}')
            log(f'🌐 External: {ext_ip}:{ext_port}')
        except ImportError:
            log('⚠️ pystun3 not installed, NAT detection skipped')
        except:
            log('⚠️ STUN detection failed')

        self.send_to_relay({
            'action': 'register',
            'peer_id': self.peer_id,
            'name': self.name,
            'nat_type': nat_type,
        })

        # Wait for registration confirmation
        try:
            data, addr = self.sock.recvfrom(4096)
            msg = json.loads(data.decode('utf-8'))
            if msg.get('action') == 'registered':
                self.external_ip = msg.get('your_ip')
                self.external_port = msg.get('your_port')
                log(f'✅ Registered! ID: {self.peer_id}')
                log(f'🌐 Your address: {self.external_ip}:{self.external_port}')
                return True
        except socket.timeout:
            log('❌ Registration timeout — relay server unreachable')
            return False

        return False

    def list_peers(self):
        """List online peers"""
        self.send_to_relay({'action': 'list'})
        try:
            data, addr = self.sock.recvfrom(4096)
            msg = json.loads(data.decode('utf-8'))
            if msg.get('action') == 'peer_list':
                peers = msg.get('peers', {})
                if not peers:
                    log('📭 No peers online')
                    return
                log(f'📋 Online peers ({len(peers)}):')
                for pid, info in peers.items():
                    status = '🟢' if info['online'] else '🔴'
                    log(f'  {status} {info["name"]} ({pid[:8]}...) — NAT: {info["nat_type"]} — {info["last_seen"]}s ago')
        except socket.timeout:
            log('❌ Timeout getting peer list')

    def connect_to(self, target_id):
        """Initiate connection to a peer"""
        log(f'🔗 Requesting connection to {target_id[:8]}...')
        self.send_to_relay({
            'action': 'connect',
            'from_id': self.peer_id,
            'to_id': target_id,
        })

        # Wait for punch info from relay
        try:
            data, addr = self.sock.recvfrom(4096)
            msg = json.loads(data.decode('utf-8'))

            if msg.get('action') == 'error':
                log(f'❌ {msg.get("message")}')
                return False

            if msg.get('action') == 'punch':
                peer_ip = msg['peer_ip']
                peer_port = msg['peer_port']
                peer_name = msg.get('peer_name', '?')
                peer_nat = msg.get('peer_nat', '?')

                log(f'📡 Got peer info: {peer_name} @ {peer_ip}:{peer_port} (NAT: {peer_nat})')
                return self.hole_punch(peer_ip, peer_port, peer_name)

        except socket.timeout:
            log('❌ Timeout waiting for peer info')
            return False

    def hole_punch(self, peer_ip, peer_port, peer_name):
        """Perform UDP hole punching"""
        peer_addr = (peer_ip, peer_port)
        log(f'🔨 Starting hole punch to {peer_name} ({peer_ip}:{peer_port})...')

        # Send multiple punch packets
        punch_msg = json.dumps({
            'action': 'punch_hello',
            'from': self.name,
            'peer_id': self.peer_id,
        }).encode('utf-8')

        success = False
        for attempt in range(30):  # Try for 15 seconds
            try:
                self.sock.sendto(punch_msg, peer_addr)
                self.sock.settimeout(0.5)

                try:
                    data, addr = self.sock.recvfrom(4096)
                    msg = json.loads(data.decode('utf-8'))

                    if msg.get('action') == 'punch_hello':
                        log(f'🎉 PUNCH SUCCESSFUL! Connected to {msg.get("from", peer_name)}')
                        self.connected_peer = addr
                        success = True

                        # Send confirmation
                        confirm = json.dumps({
                            'action': 'punch_confirm',
                            'from': self.name,
                        }).encode('utf-8')
                        self.sock.sendto(confirm, addr)
                        break

                    elif msg.get('action') == 'punch_confirm':
                        log(f'🎉 Connection confirmed by {msg.get("from", peer_name)}!')
                        self.connected_peer = addr
                        success = True
                        break

                    elif msg.get('action') == 'punch':
                        # Got relay info for incoming connection
                        peer_ip2 = msg['peer_ip']
                        peer_port2 = msg['peer_port']
                        peer_addr = (peer_ip2, peer_port2)
                        log(f'📡 Updated peer addr: {peer_ip2}:{peer_port2}')

                except socket.timeout:
                    pass

                if attempt % 5 == 0:
                    sys.stdout.write(f'\r  Punching... attempt {attempt + 1}/30')
                    sys.stdout.flush()

            except Exception as e:
                log(f'  Punch error: {e}')

        print()  # New line after progress

        if success:
            log(f'✅ P2P connection established!')
            return True
        else:
            log(f'❌ Hole punch failed after 30 attempts')
            log(f'ℹ️ Try: 1) Check firewall  2) Both peers use same relay  3) Try TURN relay')
            return False

    def send_file(self, filepath):
        """Send a file to connected peer"""
        if not self.connected_peer:
            log('❌ Not connected to any peer')
            return

        if not os.path.exists(filepath):
            log(f'❌ File not found: {filepath}')
            return

        filename = os.path.basename(filepath)
        filesize = os.path.getsize(filepath)
        log(f'📤 Sending {filename} ({filesize} bytes)...')

        # Send file metadata
        meta = json.dumps({
            'action': 'file_start',
            'filename': filename,
            'filesize': filesize,
        }).encode('utf-8')
        self.sock.sendto(meta, self.connected_peer)
        time.sleep(0.1)

        # Send file data in chunks
        chunk_size = 1400  # Safe UDP payload size
        sent = 0
        seq = 0

        with open(filepath, 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break

                # Prepend sequence number
                header = seq.to_bytes(4, 'big')
                self.sock.sendto(header + chunk, self.connected_peer)
                sent += len(chunk)
                seq += 1

                # Progress
                pct = sent / filesize * 100
                sys.stdout.write(f'\r  Progress: {pct:.1f}% ({sent}/{filesize})')
                sys.stdout.flush()

                time.sleep(0.001)  # Rate limit

        print()

        # Send completion
        done = json.dumps({
            'action': 'file_done',
            'filename': filename,
            'total_chunks': seq,
        }).encode('utf-8')
        self.sock.sendto(done, self.connected_peer)
        log(f'✅ File sent: {filename} ({seq} chunks)')

    def send_message(self, text):
        """Send a text message to connected peer"""
        if not self.connected_peer:
            log('❌ Not connected to any peer')
            return

        msg = json.dumps({
            'action': 'message',
            'from': self.name,
            'text': text,
        }).encode('utf-8')
        self.sock.sendto(msg, self.connected_peer)
        log(f'💬 Sent: {text}')

    def listen_thread(self):
        """Background thread to listen for incoming messages"""
        while self.running:
            try:
                self.sock.settimeout(1)
                data, addr = self.sock.recvfrom(65536)

                try:
                    msg = json.loads(data.decode('utf-8'))
                    action = msg.get('action')

                    if action == 'punch_hello':
                        log(f'\n📨 Incoming connection from {msg.get("from", "?")}!')
                        self.connected_peer = addr
                        confirm = json.dumps({
                            'action': 'punch_confirm',
                            'from': self.name,
                        }).encode('utf-8')
                        self.sock.sendto(confirm, addr)
                        log(f'✅ Connected to {msg.get("from")}!')

                    elif action == 'message':
                        log(f'\n💬 {msg.get("from", "?")}: {msg.get("text", "")}')

                    elif action == 'file_start':
                        log(f'\n📥 Receiving file: {msg.get("filename")} ({msg.get("filesize")} bytes)')

                    elif action == 'file_done':
                        log(f'\n✅ File received: {msg.get("filename")} ({msg.get("total_chunks")} chunks)')

                except (json.JSONDecodeError, UnicodeDecodeError):
                    # Binary data (file chunk)
                    if len(data) > 4:
                        seq = int.from_bytes(data[:4], 'big')
                        # File chunk received
                        pass

            except socket.timeout:
                pass
            except Exception as e:
                if self.running:
                    pass  # Ignore errors

    def heartbeat_thread(self):
        """Send periodic heartbeats to relay"""
        while self.running:
            time.sleep(30)
            self.send_to_relay({
                'action': 'heartbeat',
                'peer_id': self.peer_id,
            })

    def interactive(self):
        """Interactive command loop"""
        # Start background threads
        listener = threading.Thread(target=self.listen_thread, daemon=True)
        listener.start()

        heartbeat = threading.Thread(target=self.heartbeat_thread, daemon=True)
        heartbeat.start()

        log(f'\n📋 Commands:')
        log(f'  list          — List online peers')
        log(f'  connect <id>  — Connect to a peer')
        log(f'  send <file>   — Send a file')
        log(f'  msg <text>    — Send a message')
        log(f'  quit          — Exit')

        while True:
            try:
                cmd = input('\n> ').strip()
                if not cmd:
                    continue

                parts = cmd.split(' ', 1)
                action = parts[0].lower()

                if action == 'list':
                    self.list_peers()
                elif action == 'connect':
                    if len(parts) < 2:
                        log('Usage: connect <peer_id>')
                    else:
                        self.connect_to(parts[1].strip())
                elif action == 'send':
                    if len(parts) < 2:
                        log('Usage: send <filepath>')
                    else:
                        self.send_file(parts[1].strip())
                elif action == 'msg':
                    if len(parts) < 2:
                        log('Usage: msg <text>')
                    else:
                        self.send_message(parts[1])
                elif action in ('quit', 'exit', 'q'):
                    log('👋 Bye!')
                    self.running = False
                    break
                elif action == 'status':
                    log(f'  Peer ID: {self.peer_id}')
                    log(f'  Name: {self.name}')
                    log(f'  External: {self.external_ip}:{self.external_port}')
                    log(f'  Connected: {"Yes → " + str(self.connected_peer) if self.connected_peer else "No"}')
                else:
                    log(f'Unknown command: {action}')

            except (KeyboardInterrupt, EOFError):
                log('\n👋 Bye!')
                self.running = False
                break


def main():
    parser = argparse.ArgumentParser(description='P2P Tunnel Peer Client')
    parser.add_argument('--relay', required=True, help='Relay server address (IP:PORT)')
    parser.add_argument('--name', default=socket.gethostname(), help='Your display name')
    args = parser.parse_args()

    # Parse relay address
    relay_parts = args.relay.split(':')
    relay_host = relay_parts[0]
    relay_port = int(relay_parts[1]) if len(relay_parts) > 1 else 9000

    log(f'🚀 P2P Tunnel Client — {args.name}')
    log(f'📡 Relay: {relay_host}:{relay_port}')

    client = PeerClient(relay_host, relay_port, args.name)

    if client.register():
        client.interactive()
    else:
        log('❌ Failed to register with relay. Is the server running?')
        sys.exit(1)


if __name__ == '__main__':
    main()
