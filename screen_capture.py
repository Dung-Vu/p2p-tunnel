#!/usr/bin/env python3
"""
Remote Access Tunnel — Screen Capture Module
Capture screenshots and process list from remote machine.
"""

import asyncio
import base64
import json
import os
import platform
import sys
from typing import Any


async def take_screenshot(quality: int = 70) -> dict:
    """Take a screenshot. Returns {data: base64, width, height, format}."""
    try:
        import mss
        with mss.mss() as sct:
            monitor = sct.monitors[1]  # Primary monitor
            img = sct.grab(monitor)

            # Convert to PNG
            from mss.tools import to_png
            png_data = to_png(img.rgb, img.size)

            return {
                'success': True,
                'data': base64.b64encode(png_data).decode('ascii'),
                'width': img.width,
                'height': img.height,
                'format': 'png',
                'size': len(png_data),
            }
    except ImportError:
        # Fallback: use platform-specific tools
        return await _screenshot_fallback()
    except Exception as e:
        return {'success': False, 'error': str(e)}


async def _screenshot_fallback() -> dict:
    """Fallback screenshot using system tools."""
    if platform.system() == 'Windows':
        try:
            # Use PowerShell to capture screen
            ps_script = '''
            Add-Type -AssemblyName System.Windows.Forms
            $screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
            $bitmap = New-Object System.Drawing.Bitmap($screen.Width, $screen.Height)
            $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
            $graphics.CopyFromScreen($screen.Location, [System.Drawing.Point]::Empty, $screen.Size)
            $ms = New-Object System.IO.MemoryStream
            $bitmap.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
            [Convert]::ToBase64String($ms.ToArray())
            '''
            proc = await asyncio.create_subprocess_exec(
                'powershell', '-NoProfile', '-Command', ps_script,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=10)

            if proc.returncode == 0 and stdout:
                data = stdout.decode('utf-8').strip()
                return {
                    'success': True,
                    'data': data,
                    'format': 'png',
                    'size': len(base64.b64decode(data)),
                }
        except Exception as e:
            return {'success': False, 'error': f'PowerShell screenshot failed: {e}'}

    return {'success': False, 'error': 'No screenshot tool available. Install: pip install mss'}


async def get_process_list(sort_by: str = 'cpu') -> list[dict]:
    """Get list of running processes. Uses tasklist on Windows for speed."""
    processes: list[dict] = []

    if platform.system() == 'Windows':
        # tasklist is MUCH faster than psutil on Windows (instant vs 16s)
        proc = await asyncio.create_subprocess_exec(
            'tasklist', '/fo', 'csv', '/nh',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        for line in stdout.decode('utf-8', errors='replace').strip().split('\n'):
            parts = line.strip().strip('"').split('","')
            if len(parts) >= 5:
                mem_str = parts[4].replace(',', '').replace(' K', '').replace('.', '').strip()
                processes.append({
                    'pid': int(parts[1]) if parts[1].strip().isdigit() else 0,
                    'name': parts[0],
                    'cpu': 0,
                    'memory': int(mem_str) * 1024 if mem_str.isdigit() else 0,
                    'status': parts[2] if len(parts) > 2 else 'unknown',
                })
    else:
        # Non-Windows: use psutil
        try:
            import psutil

            def _collect() -> list[dict]:
                procs = []
                for p in psutil.process_iter(['pid', 'name', 'memory_info', 'status']):
                    try:
                        info = p.info
                        mem = info.get('memory_info')
                        procs.append({
                            'pid': info['pid'],
                            'name': info.get('name', 'unknown'),
                            'cpu': 0,
                            'memory': mem.rss if mem else 0,
                            'status': info.get('status', 'unknown'),
                        })
                    except Exception:
                        pass
                return procs

            loop = asyncio.get_event_loop()
            processes = await loop.run_in_executor(None, _collect)
        except ImportError:
            pass

    # Sort
    key_map = {
        'cpu': lambda p: p['memory'],  # CPU not available from tasklist, sort by memory
        'memory': lambda p: p['memory'],
        'name': lambda p: p['name'].lower(),
        'pid': lambda p: p['pid'],
    }
    processes.sort(key=key_map.get(sort_by, key_map['memory']), reverse=sort_by != 'name')

    return processes[:100]  # Top 100


async def kill_process(pid: int) -> dict:
    """Kill a process by PID."""
    try:
        import psutil
        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except psutil.TimeoutExpired:
            proc.kill()
        return {'success': True, 'pid': pid}
    except ImportError:
        if platform.system() == 'Windows':
            proc = await asyncio.create_subprocess_exec(
                'taskkill', '/pid', str(pid), '/f',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            return {'success': proc.returncode == 0, 'pid': pid, 'error': stderr.decode() if proc.returncode else ''}
        return {'success': False, 'error': 'psutil not installed'}
    except Exception as e:
        return {'success': False, 'error': str(e)}
