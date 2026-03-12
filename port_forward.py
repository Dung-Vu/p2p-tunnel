#!/usr/bin/env python3
"""
Remote Access Tunnel — Port Forwarding Module
Forward TCP ports through the WebSocket tunnel.

Usage (in tunnel_client.py):
    forward 3000:localhost:3000    Forward remote:3000 → local:3000
    forward -L 8080:localhost:80   SSH-style local forwarding
    forwards                      List active forwards
    unforward 3000                Stop a forward
"""

import asyncio
import json
import base64
from typing import Any


class PortForwarder:
    """Manager for bidirectional TCP port forwarding over WebSocket."""

    def __init__(self, send_func: Any):
        self._send_async = send_func
        self.forwards: dict[int, dict] = {}  # local_port -> info
        self._servers: dict[int, asyncio.Server] = {}
        self._connections: dict[str, asyncio.StreamWriter] = {}

    async def start_forward(self, local_port: int, remote_host: str, remote_port: int) -> bool:
        """Start forwarding local_port → remote_host:remote_port via tunnel."""
        if local_port in self._servers:
            return False  # Already forwarding

        # Start local TCP server
        server = await asyncio.start_server(
            lambda r, w: self._handle_connection(r, w, local_port, remote_host, remote_port),
            '127.0.0.1',
            local_port,
        )

        self._servers[local_port] = server
        self.forwards[local_port] = {
            'local_port': local_port,
            'remote_host': remote_host,
            'remote_port': remote_port,
            'connections': 0,
        }

        return True

    async def stop_forward(self, local_port: int) -> bool:
        """Stop forwarding a port."""
        server = self._servers.pop(local_port, None)
        if server:
            server.close()
            await server.wait_closed()
            self.forwards.pop(local_port, None)
            return True
        return False

    async def stop_all(self) -> None:
        """Stop all forwards."""
        for port in list(self._servers.keys()):
            await self.stop_forward(port)

    async def _handle_connection(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        local_port: int,
        remote_host: str,
        remote_port: int,
    ) -> None:
        """Handle incoming TCP connection on local port."""
        conn_id = f'{local_port}:{id(writer)}'

        if local_port in self.forwards:
            self.forwards[local_port]['connections'] += 1

        # Tell server to connect to remote_host:remote_port
        asyncio.create_task(self._send_async('port_forward_open',
            conn_id=conn_id, remote_host=remote_host, remote_port=remote_port,
        ))

        self._connections[conn_id] = writer

        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                # Send data to remote via tunnel
                asyncio.create_task(self._send_async('port_forward_data',
                    conn_id=conn_id,
                    data=base64.b64encode(data).decode('ascii'),
                ))
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            asyncio.create_task(self._send_async('port_forward_close', conn_id=conn_id))
            self._connections.pop(conn_id, None)
            writer.close()

            if local_port in self.forwards:
                self.forwards[local_port]['connections'] -= 1

    async def handle_incoming_data(self, conn_id: str, data_b64: str) -> None:
        """Handle data received from remote end of the forward."""
        writer = self._connections.get(conn_id)
        if writer and not writer.is_closing():
            writer.write(base64.b64decode(data_b64))
            await writer.drain()

    async def handle_close(self, conn_id: str) -> None:
        """Handle remote end closing the connection."""
        writer = self._connections.pop(conn_id, None)
        if writer and not writer.is_closing():
            writer.close()

    def list_forwards(self) -> list[dict]:
        """List active forwards."""
        return list(self.forwards.values())


# ─── Server-side Handler ─────────────────────────────────────

class PortForwardServer:
    """Server-side port forward handler — connects to target and relays data."""

    def __init__(self, send_func: Any):
        self.send = send_func
        self._connections: dict[str, tuple[asyncio.StreamReader, asyncio.StreamWriter]] = {}

    async def handle_open(self, conn_id: str, remote_host: str, remote_port: int) -> None:
        """Open connection to target host:port."""
        try:
            reader, writer = await asyncio.open_connection(remote_host, remote_port)
            self._connections[conn_id] = (reader, writer)

            # Start reading from remote
            asyncio.create_task(self._relay_from_remote(conn_id, reader))

            self.send('port_forward_opened', {'conn_id': conn_id})
        except Exception as e:
            self.send('port_forward_error', {
                'conn_id': conn_id,
                'error': str(e),
            })

    async def _relay_from_remote(self, conn_id: str, reader: asyncio.StreamReader) -> None:
        """Read data from remote target and send back through tunnel."""
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                self.send('port_forward_data', {
                    'conn_id': conn_id,
                    'data': base64.b64encode(data).decode('ascii'),
                })
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self.send('port_forward_close', {'conn_id': conn_id})
            await self.handle_close(conn_id)

    async def handle_data(self, conn_id: str, data_b64: str) -> None:
        """Write data to remote target."""
        conn = self._connections.get(conn_id)
        if conn:
            _, writer = conn
            if not writer.is_closing():
                writer.write(base64.b64decode(data_b64))
                await writer.drain()

    async def handle_close(self, conn_id: str) -> None:
        """Close connection to remote target."""
        conn = self._connections.pop(conn_id, None)
        if conn:
            _, writer = conn
            if not writer.is_closing():
                writer.close()

    async def close_all(self) -> None:
        """Close all connections."""
        for conn_id in list(self._connections.keys()):
            await self.handle_close(conn_id)
