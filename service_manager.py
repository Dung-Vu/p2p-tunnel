#!/usr/bin/env python3
"""
Remote Access Tunnel — Service Manager
Install/uninstall/manage the tunnel server as a Windows Service.

Usage:
    python service_manager.py install    Install as Windows Service
    python service_manager.py uninstall  Remove Windows Service
    python service_manager.py start      Start the service
    python service_manager.py stop       Stop the service
    python service_manager.py restart    Restart the service
    python service_manager.py status     Show service status
    python service_manager.py run        Run in foreground (non-service mode)
"""

import argparse
import os
import sys
import subprocess
import shutil
from pathlib import Path

SERVICE_NAME = 'TunnelServer'
SERVICE_DISPLAY = 'Remote Access Tunnel Server'
SERVICE_DESC = 'WebSocket-based remote access tunnel server with HMAC-SHA256 authentication.'


def get_python_path() -> str:
    """Get the full path to current Python executable."""
    return sys.executable


def get_script_dir() -> Path:
    """Get directory of this script."""
    return Path(__file__).resolve().parent


def get_config_path() -> Path:
    """Get config file path."""
    return get_script_dir() / 'config.yaml'


def load_config() -> dict:
    """Load config from config.yaml."""
    config_path = get_config_path()
    if not config_path.exists():
        print(f'❌ Config not found: {config_path}')
        print(f'   Copy config.yaml.example to config.yaml and edit it')
        sys.exit(1)

    try:
        import yaml
        with open(config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    except ImportError:
        # Fallback: parse YAML manually for simple config
        return _parse_simple_yaml(config_path)


def _parse_simple_yaml(path: Path) -> dict:
    """Very basic YAML parser for our simple config structure."""
    config: dict = {'server': {}, 'logging': {}}
    current_section = ''

    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue

            if not line.startswith(' ') and stripped.endswith(':'):
                current_section = stripped[:-1]
                if current_section not in config:
                    config[current_section] = {}
                continue

            if ':' in stripped:
                key, val = stripped.split(':', 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")

                if val.lower() == 'null' or val.lower() == 'none':
                    val_parsed = None
                elif val.isdigit():
                    val_parsed = int(val)
                else:
                    val_parsed = val

                if current_section and current_section in config:
                    config[current_section][key] = val_parsed
                else:
                    config[key] = val_parsed

    return config


def build_server_cmd(config: dict) -> list[str]:
    """Build the command to run tunnel_server.py from config."""
    python = get_python_path()
    script = str(get_script_dir() / 'tunnel_server.py')

    srv = config.get('server', {})
    log_cfg = config.get('logging', {})

    cmd = [python, script]
    cmd.extend(['--port', str(srv.get('port', 8765))])
    cmd.extend(['--bind', str(srv.get('bind', '0.0.0.0'))])
    cmd.extend(['--secret', str(srv.get('secret', ''))])

    # E2E encryption
    if srv.get('encrypt', False):
        cmd.append('--encrypt')

    log_file = log_cfg.get('file')
    if log_file:
        if not os.path.isabs(log_file):
            log_file = str(get_script_dir() / log_file)
        cmd.extend(['--log', log_file])

    return cmd


# ─────────────────────────────────────────────────────────────
# NSSM-based Service Management (recommended for Windows)
# ─────────────────────────────────────────────────────────────

def find_nssm() -> str | None:
    """Find nssm.exe in PATH or script directory."""
    # Check PATH
    nssm = shutil.which('nssm')
    if nssm:
        return nssm

    # Check script dir
    local = get_script_dir() / 'nssm.exe'
    if local.exists():
        return str(local)

    return None


def use_sc_fallback() -> bool:
    """Check if we should use sc.exe (built-in) instead of nssm."""
    return find_nssm() is None


def cmd_install() -> None:
    """Install the tunnel server as a Windows service."""
    config = load_config()
    server_cmd = build_server_cmd(config)

    if not config.get('server', {}).get('secret') or \
       config['server']['secret'] == 'CHANGE_THIS_TO_A_STRONG_SECRET':
        print('❌ You must set a real secret in config.yaml first!')
        print(f'   Edit: {get_config_path()}')
        return

    nssm = find_nssm()

    if nssm:
        print(f'📦 Using NSSM: {nssm}')
        _install_nssm(nssm, server_cmd)
    else:
        print('📦 Using sc.exe (built-in)')
        print('   💡 For better service management, install NSSM:')
        print('      https://nssm.cc/download')
        _install_sc(server_cmd)


def _install_nssm(nssm: str, cmd: list[str]) -> None:
    """Install using NSSM (Non-Sucking Service Manager)."""
    try:
        # Remove existing if any
        subprocess.run([nssm, 'stop', SERVICE_NAME],
                       capture_output=True, timeout=10)
        subprocess.run([nssm, 'remove', SERVICE_NAME, 'confirm'],
                       capture_output=True, timeout=10)

        # Install
        r = subprocess.run(
            [nssm, 'install', SERVICE_NAME, cmd[0], *cmd[1:]],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0:
            print(f'❌ Install failed: {r.stderr}')
            return

        # Set display name and description
        subprocess.run([nssm, 'set', SERVICE_NAME, 'DisplayName', SERVICE_DISPLAY],
                       capture_output=True, timeout=10)
        subprocess.run([nssm, 'set', SERVICE_NAME, 'Description', SERVICE_DESC],
                       capture_output=True, timeout=10)

        # Set startup directory
        subprocess.run([nssm, 'set', SERVICE_NAME, 'AppDirectory', str(get_script_dir())],
                       capture_output=True, timeout=10)

        # Auto-start
        subprocess.run([nssm, 'set', SERVICE_NAME, 'Start', 'SERVICE_AUTO_START'],
                       capture_output=True, timeout=10)

        # Restart on failure
        subprocess.run([nssm, 'set', SERVICE_NAME, 'AppExit', 'Default', 'Restart'],
                       capture_output=True, timeout=10)

        print(f'✅ Service "{SERVICE_NAME}" installed successfully')
        print(f'   Run: python service_manager.py start')

    except subprocess.TimeoutExpired:
        print('❌ NSSM timed out')
    except Exception as e:
        print(f'❌ Install error: {e}')


def _install_sc(cmd: list[str]) -> None:
    """Install using sc.exe (Windows built-in, less features)."""
    # sc.exe needs a single binary path — we create a wrapper batch file
    bat_path = get_script_dir() / 'tunnel_service.bat'
    with open(bat_path, 'w', encoding='utf-8') as f:
        f.write('@echo off\n')
        f.write(' '.join(f'"{c}"' for c in cmd) + '\n')

    print(f'📝 Created wrapper: {bat_path}')
    print(f'⚠️ sc.exe cannot directly run Python scripts as services.')
    print(f'   Please install NSSM for proper service support:')
    print(f'   https://nssm.cc/download')
    print(f'')
    print(f'   Alternative: use Task Scheduler to run on startup:')
    print(f'   python service_manager.py install-task')


def cmd_uninstall() -> None:
    nssm = find_nssm()
    if nssm:
        subprocess.run([nssm, 'stop', SERVICE_NAME], capture_output=True, timeout=10)
        r = subprocess.run([nssm, 'remove', SERVICE_NAME, 'confirm'],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            print(f'✅ Service "{SERVICE_NAME}" removed')
        else:
            print(f'❌ Remove failed: {r.stderr}')
    else:
        r = subprocess.run(['sc', 'delete', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
        print(r.stdout or r.stderr)


def cmd_start() -> None:
    nssm = find_nssm()
    if nssm:
        r = subprocess.run([nssm, 'start', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
    else:
        r = subprocess.run(['sc', 'start', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
    print(r.stdout.strip() if r.stdout else r.stderr.strip())


def cmd_stop() -> None:
    nssm = find_nssm()
    if nssm:
        r = subprocess.run([nssm, 'stop', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
    else:
        r = subprocess.run(['sc', 'stop', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
    print(r.stdout.strip() if r.stdout else r.stderr.strip())


def cmd_restart() -> None:
    cmd_stop()
    import time
    time.sleep(2)
    cmd_start()


def cmd_status() -> None:
    nssm = find_nssm()
    if nssm:
        r = subprocess.run([nssm, 'status', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
        status = r.stdout.strip()
    else:
        r = subprocess.run(['sc', 'query', SERVICE_NAME],
                           capture_output=True, text=True, timeout=10)
        status = r.stdout.strip()

    print(f'\n  Service: {SERVICE_NAME}')
    print(f'  Status:  {status}')
    print(f'  Config:  {get_config_path()}\n')


def cmd_install_task() -> None:
    """Register as a Windows Task Scheduler task (alternative to service)."""
    config = load_config()
    server_cmd = build_server_cmd(config)

    if not config.get('server', {}).get('secret') or \
       config['server']['secret'] == 'CHANGE_THIS_TO_A_STRONG_SECRET':
        print('❌ You must set a real secret in config.yaml first!')
        return

    task_name = 'TunnelServer'
    cmd_str = ' '.join(f'"{c}"' for c in server_cmd)

    # Create XML for task
    xml_content = f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{SERVICE_DESC}</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions>
    <Exec>
      <Command>{server_cmd[0]}</Command>
      <Arguments>{' '.join(f'"{a}"' if ' ' in a else a for a in server_cmd[1:])}</Arguments>
      <WorkingDirectory>{get_script_dir()}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>'''

    xml_path = get_script_dir() / 'tunnel_task.xml'
    with open(xml_path, 'w', encoding='utf-16') as f:
        f.write(xml_content)

    r = subprocess.run(
        ['schtasks', '/Create', '/TN', task_name, '/XML', str(xml_path), '/F'],
        capture_output=True, text=True, timeout=15,
    )

    if r.returncode == 0:
        print(f'✅ Scheduled task "{task_name}" created')
        print(f'   → Runs at login, auto-restarts on failure')
        print(f'   Start now: schtasks /Run /TN {task_name}')
    else:
        print(f'❌ Failed: {r.stderr}')
        print(f'   Try running as Administrator')


def cmd_run() -> None:
    """Run tunnel server in foreground."""
    config = load_config()
    server_cmd = build_server_cmd(config)
    print(f'🚀 Running: {" ".join(server_cmd)}')
    os.execv(server_cmd[0], server_cmd)


def cmd_generate_secret() -> None:
    """Generate a secure random secret key."""
    secret = os.urandom(32).hex()
    print(f'\n🔑 Generated secret (64 chars):')
    print(f'   {secret}')
    print(f'\n   Copy this to config.yaml → server.secret')
    print(f'   Also use this as --secret when running the client\n')


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Remote Access Tunnel — Service Manager',
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument('command', choices=[
        'install', 'uninstall', 'start', 'stop', 'restart',
        'status', 'install-task', 'run', 'generate-secret',
    ], help='''
install          Install as Windows Service (requires NSSM)
uninstall        Remove the service
start            Start the service
stop             Stop the service
restart          Restart the service
status           Show service status
install-task     Register as Task Scheduler task (auto-start on login)
run              Run in foreground (for testing)
generate-secret  Generate a secure random secret key
''')

    args = parser.parse_args()

    cmds = {
        'install': cmd_install,
        'uninstall': cmd_uninstall,
        'start': cmd_start,
        'stop': cmd_stop,
        'restart': cmd_restart,
        'status': cmd_status,
        'install-task': cmd_install_task,
        'run': cmd_run,
        'generate-secret': cmd_generate_secret,
    }

    cmds[args.command]()


if __name__ == '__main__':
    main()
