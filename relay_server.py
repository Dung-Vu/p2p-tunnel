#!/usr/bin/env python3
"""
P2P Tunnel — Relay Server
Runs on a public VPS (or machine with port forwarding).
Brokers connections between two peers for NAT hole punching.

Usage: python relay_server.py [--port 9000]
"""

import socket
import threading
import json
import time
import hashlib
import argparse
from datetime import datetime

# Store registered peers: {peer_id: (addr, timestamp, peer_info)}
peers = {}
peers_lock = threading.Lock()

# Store pending connections: {session_id: {peer_a, peer_b, ...}}
sessions = {}


def log(msg):
    ts = datetime.now().strftime('%H:%M:%S')
    print(f'[{ts}] {msg}')


def handle_registration(server_sock, data, addr):
    """Handle peer registration"""
    try:
        msg = json.loads(data.decode('utf-8'))
    except:
        return

    action = msg.get('action')

    if action == 'register':
        peer_id = msg.get('peer_id', '')
        if not peer_id:
            return

        with peers_lock:
            peers[peer_id] = {
                'addr': addr,
                'timestamp': time.time(),
                'nat_type': msg.get('nat_type', 'unknown'),
                'name': msg.get('name', peer_id[:8]),
            }

        log(f'📡 Peer registered: {peer_id[:8]}... @ {addr[0]}:{addr[1]} (NAT: {msg.get("nat_type", "?")})')

        # Send back confirmation with external address
        response = json.dumps({
            'action': 'registered',
            'your_ip': addr[0],
            'your_port': addr[1],
            'peer_id': peer_id,
        }).encode('utf-8')
        server_sock.sendto(response, addr)

    elif action == 'connect':
        # Peer wants to connect to another peer
        from_id = msg.get('from_id', '')
        to_id = msg.get('to_id', '')

        with peers_lock:
            target = peers.get(to_id)
            source = peers.get(from_id)

        if not target:
            response = json.dumps({
                'action': 'error',
                'message': f'Peer {to_id[:8]}... not found. Available: {list(peers.keys())}',
            }).encode('utf-8')
            server_sock.sendto(response, addr)
            return

        if not source:
            response = json.dumps({
                'action': 'error',
                'message': 'You must register first',
            }).encode('utf-8')
            server_sock.sendto(response, addr)
            return

        log(f'🔗 Connection request: {from_id[:8]}... → {to_id[:8]}...')

        # Send each peer the other's address for hole punching
        # Tell source about target
        punch_info_for_source = json.dumps({
            'action': 'punch',
            'peer_ip': target['addr'][0],
            'peer_port': target['addr'][1],
            'peer_id': to_id,
            'peer_name': target['name'],
            'peer_nat': target['nat_type'],
        }).encode('utf-8')
        server_sock.sendto(punch_info_for_source, source['addr'])

        # Tell target about source
        punch_info_for_target = json.dumps({
            'action': 'punch',
            'peer_ip': source['addr'][0],
            'peer_port': source['addr'][1],
            'peer_id': from_id,
            'peer_name': source['name'],
            'peer_nat': source['nat_type'],
        }).encode('utf-8')
        server_sock.sendto(punch_info_for_target, target['addr'])

        log(f'📤 Sent punch info to both peers')

    elif action == 'heartbeat':
        peer_id = msg.get('peer_id', '')
        with peers_lock:
            if peer_id in peers:
                peers[peer_id]['timestamp'] = time.time()
                peers[peer_id]['addr'] = addr  # Update addr in case NAT port changed

    elif action == 'list':
        with peers_lock:
            online = {
                pid: {
                    'name': info['name'],
                    'nat_type': info['nat_type'],
                    'online': time.time() - info['timestamp'] < 60,
                    'last_seen': int(time.time() - info['timestamp']),
                }
                for pid, info in peers.items()
                if time.time() - info['timestamp'] < 300  # 5 min timeout
            }

        response = json.dumps({
            'action': 'peer_list',
            'peers': online,
            'count': len(online),
        }).encode('utf-8')
        server_sock.sendto(response, addr)


def cleanup_thread():
    """Remove stale peers"""
    while True:
        time.sleep(60)
        now = time.time()
        with peers_lock:
            stale = [pid for pid, info in peers.items() if now - info['timestamp'] > 300]
            for pid in stale:
                log(f'🗑️ Removed stale peer: {pid[:8]}...')
                del peers[pid]


def main():
    parser = argparse.ArgumentParser(description='P2P Tunnel Relay Server')
    parser.add_argument('--port', type=int, default=9000, help='UDP port (default: 9000)')
    parser.add_argument('--bind', default='0.0.0.0', help='Bind address (default: 0.0.0.0)')
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.bind, args.port))

    log(f'🚀 P2P Relay Server running on {args.bind}:{args.port}')
    log(f'📡 Waiting for peer registrations...')

    # Start cleanup thread
    t = threading.Thread(target=cleanup_thread, daemon=True)
    t.start()

    while True:
        try:
            data, addr = sock.recvfrom(4096)
            threading.Thread(
                target=handle_registration,
                args=(sock, data, addr),
                daemon=True,
            ).start()
        except KeyboardInterrupt:
            log('Shutting down...')
            break
        except Exception as e:
            log(f'Error: {e}')


if __name__ == '__main__':
    main()
