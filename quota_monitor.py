#!/usr/bin/env python3
"""
Antigravity Quota Monitor — Real-time AI model usage quotas

Finds the Antigravity language server process, extracts CSRF token,
and queries the GetUserStatus gRPC API to get quota data.

Usage:
    python quota_monitor.py              # One-shot check
    python quota_monitor.py --watch      # Continuous monitoring (every 30s)
    python quota_monitor.py --json       # JSON output
    python quota_monitor.py --telegram   # Send to Telegram
"""

import subprocess
import json
import ssl
import urllib.request
import re
import time
import sys
import argparse
from datetime import datetime, timedelta


# ============================================================================
# Model name mapping (from Antigravity's internal IDs)
# ============================================================================

MODEL_NAMES = {
    'MODEL_PLACEHOLDER_M12': 'Claude Opus 4.6',
    'MODEL_CLAUDE_4_5_SONNET': 'Claude Sonnet 4.6',
    'MODEL_CLAUDE_4_5_SONNET_THINKING': 'Claude Sonnet 4.6 Thinking',
    'MODEL_PLACEHOLDER_M18': 'Gemini 3 Flash',
    'MODEL_PLACEHOLDER_M7': 'Gemini 3.1 Pro High',
    'MODEL_PLACEHOLDER_M8': 'Gemini 3.1 Pro Low',
    'MODEL_PLACEHOLDER_M9': 'Gemini 3.1 Pro Image',
    'MODEL_OPENAI_GPT_OSS_120B_MEDIUM': 'GPT-OSS 120B',
}

THRESHOLDS = {'WARNING': 30, 'CRITICAL': 10}


# ============================================================================
# Process Discovery
# ============================================================================

def find_language_server():
    """Find Antigravity language server process, extract port + CSRF token"""
    try:
        # PowerShell command to find processes with csrf_token
        cmd = (
            'powershell -NoProfile -Command "'
            '[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; '
            'Get-CimInstance Win32_Process | '
            "Where-Object { $_.CommandLine -match 'csrf_token' } | "
            'Select-Object ProcessId,Name,CommandLine | '
            'ConvertTo-Json"'
        )
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, shell=True)
        stdout = result.stdout.strip()

        if not stdout:
            return None

        # Parse JSON
        try:
            json_start = stdout.index('[') if '[' in stdout else stdout.index('{')
            data = json.loads(stdout[json_start:])
            processes = data if isinstance(data, list) else [data]
        except (json.JSONDecodeError, ValueError):
            return None

        # Find Antigravity process
        for proc in processes:
            cmd_line = proc.get('CommandLine', '')

            if '--extension_server_port' not in cmd_line or '--csrf_token' not in cmd_line:
                continue
            if not re.search(r'--app_data_dir\s+antigravity\b', cmd_line, re.IGNORECASE):
                continue

            # Extract CSRF token
            token_match = re.search(r'--csrf_token[=\s]+([a-f0-9-]+)', cmd_line, re.IGNORECASE)
            if not token_match:
                continue

            token = token_match.group(1)
            pid = proc.get('ProcessId', 0)

            # Get listening ports for this process
            ports = get_process_ports(pid)

            for port in ports:
                if test_api_port(port, token):
                    return {'port': port, 'token': token, 'pid': pid}

        return None

    except Exception as e:
        print(f'Error finding language server: {e}', file=sys.stderr)
        return None


def get_process_ports(pid):
    """Get listening TCP ports for a process"""
    try:
        cmd = (
            f'powershell -NoProfile -NonInteractive -Command "'
            f'$ports = Get-NetTCPConnection -State Listen -OwningProcess {pid} '
            f'-ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort; '
            f'if ($ports) {{ $ports | Sort-Object -Unique }}"'
        )
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5, shell=True)
        ports = [int(p) for p in re.findall(r'\b\d{1,5}\b', result.stdout) if 0 < int(p) <= 65535]
        return sorted(set(ports), reverse=True)  # Try higher ports first
    except:
        return []


def test_api_port(port, token):
    """Test if a port responds to the GetUserStatus API"""
    try:
        data = json.dumps({'metadata': {'ideName': 'antigravity'}}).encode()
        req = urllib.request.Request(
            f'https://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/GetUserStatus',
            data=data,
            headers={
                'Content-Type': 'application/json',
                'Connect-Protocol-Version': '1',
                'X-Codeium-Csrf-Token': token,
            },
            method='POST',
        )
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        with urllib.request.urlopen(req, timeout=3, context=ctx) as resp:
            return resp.status == 200
    except:
        return False


# ============================================================================
# Quota Fetching
# ============================================================================

def fetch_quotas(conn):
    """Fetch quota data from the language server API"""
    try:
        data = json.dumps({'metadata': {'ideName': 'antigravity'}}).encode()
        req = urllib.request.Request(
            f'https://127.0.0.1:{conn["port"]}/exa.language_server_pb.LanguageServerService/GetUserStatus',
            data=data,
            headers={
                'Content-Type': 'application/json',
                'Connect-Protocol-Version': '1',
                'X-Codeium-Csrf-Token': conn['token'],
            },
            method='POST',
        )
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            raw = json.loads(resp.read().decode())

        models = []
        # Parse the response — structure varies, try common paths
        user_status = raw
        if 'modelStatuses' in raw:
            status_list = raw['modelStatuses']
        elif 'model_statuses' in raw:
            status_list = raw['model_statuses']
        elif 'modelQuotas' in raw:
            status_list = raw['modelQuotas']
        else:
            # Try to find quota data in nested structure
            status_list = []
            for key in raw:
                if isinstance(raw[key], list):
                    status_list = raw[key]
                    break

        for item in status_list:
            model_id = item.get('model', item.get('modelId', item.get('id', 'unknown')))
            remaining = item.get('remaining', item.get('requestsRemaining', 0))
            limit = item.get('limit', item.get('requestsLimit', 0))

            if limit == 0:
                continue

            pct = round((remaining / limit) * 100, 1) if limit > 0 else 0

            # Determine status
            if pct <= 0:
                status = 'exhausted'
            elif pct <= THRESHOLDS['CRITICAL']:
                status = 'danger'
            elif pct <= THRESHOLDS['WARNING']:
                status = 'warning'
            else:
                status = 'healthy'

            # Reset time
            reset_at = item.get('resetAt', item.get('reset_at', None))
            reset_in = None
            if reset_at:
                try:
                    reset_dt = datetime.fromtimestamp(int(reset_at))
                    delta = reset_dt - datetime.now()
                    if delta.total_seconds() > 0:
                        hours = int(delta.total_seconds() // 3600)
                        mins = int((delta.total_seconds() % 3600) // 60)
                        reset_in = f'{hours}h {mins}m'
                except:
                    pass

            name = MODEL_NAMES.get(model_id, model_id)
            models.append({
                'id': model_id,
                'name': name,
                'remaining': remaining,
                'limit': limit,
                'percent': pct,
                'status': status,
                'reset_at': reset_at,
                'reset_in': reset_in,
            })

        return {
            'available': True,
            'models': models,
            'fetched_at': datetime.now().isoformat(),
            'raw': raw,  # Keep raw for debugging
        }

    except Exception as e:
        return {
            'available': False,
            'models': [],
            'error': str(e),
        }


# ============================================================================
# Display
# ============================================================================

STATUS_EMOJI = {
    'healthy': '🟢',
    'warning': '🟡',
    'danger': '🔴',
    'exhausted': '⚫',
}


def display_quotas(result, compact=False):
    """Pretty-print quota data"""
    if not result['available']:
        print(f'❌ Error: {result.get("error", "Unknown")}')
        return

    models = result['models']
    if not models:
        print('📋 No quota data available')
        print(f'Raw response: {json.dumps(result.get("raw", {}), indent=2)[:500]}')
        return

    ts = datetime.now().strftime('%H:%M:%S')
    print(f'\n📊 Antigravity Quota — {ts}')
    print('━' * 50)

    for m in models:
        emoji = STATUS_EMOJI.get(m['status'], '⚪')
        bar_len = 20
        filled = int(m['percent'] / 100 * bar_len)
        bar = '█' * filled + '░' * (bar_len - filled)

        name = m['name'][:25].ljust(25)
        pct_str = f'{m["percent"]:5.1f}%'
        count_str = f'{m["remaining"]}/{m["limit"]}'

        print(f'{emoji} {name} [{bar}] {pct_str}  ({count_str})')
        if m['reset_in']:
            print(f'   Reset in: {m["reset_in"]}')

    print('━' * 50)


def format_telegram(result):
    """Format quota data for Telegram message"""
    if not result['available']:
        return f'❌ Quota Error: {result.get("error", "Unknown")}'

    models = result['models']
    if not models:
        return '📋 No quota data available'

    ts = datetime.now().strftime('%H:%M VN')
    lines = [f'📊 Antigravity Quota — {ts}', '']

    for m in models:
        emoji = STATUS_EMOJI.get(m['status'], '⚪')
        pct = f'{m["percent"]:.0f}%'
        lines.append(f'{emoji} {m["name"]}: {pct} ({m["remaining"]}/{m["limit"]})')
        if m['reset_in']:
            lines.append(f'   ⏳ Reset: {m["reset_in"]}')

    return '\n'.join(lines)


# ============================================================================
# Main
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description='Antigravity Quota Monitor')
    parser.add_argument('--watch', action='store_true', help='Continuous monitoring')
    parser.add_argument('--interval', type=int, default=30, help='Watch interval (seconds)')
    parser.add_argument('--json', action='store_true', help='JSON output')
    parser.add_argument('--telegram', action='store_true', help='Send to Telegram')
    args = parser.parse_args()

    print('🔍 Finding Antigravity language server...')
    conn = find_language_server()

    if not conn:
        print('❌ Antigravity language server not found!')
        print('   Make sure Antigravity IDE is running.')
        sys.exit(1)

    print(f'✅ Found on port {conn["port"]} (PID: {conn["pid"]})')

    while True:
        result = fetch_quotas(conn)

        if args.json:
            # Remove raw from JSON output
            output = {k: v for k, v in result.items() if k != 'raw'}
            print(json.dumps(output, indent=2))
        elif args.telegram:
            msg = format_telegram(result)
            print(msg)
            # TODO: Send via Telegram bot
        else:
            display_quotas(result)

        if not args.watch:
            break

        time.sleep(args.interval)


if __name__ == '__main__':
    main()
