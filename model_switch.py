#!/usr/bin/env python3
"""
Antigravity Model Switcher — Switch AI model via CDP

Uses Chrome DevTools Protocol to interact with Antigravity IDE's 
model selector dropdown. Supports getting current model and switching
to a different one.

Prerequisites:
    Start Antigravity with: --remote-debugging-port=9222

Usage:
    python model_switch.py                          # Show current model & mode
    python model_switch.py --list                   # List available models
    python model_switch.py --set "Gemini 3 Flash"   # Switch to model
    python model_switch.py --mode "Fast"            # Switch conversation mode
"""

import json
import ssl
import urllib.request
import argparse
import sys
import time
import websocket  # pip install websocket-client


# ============================================================================
# Constants
# ============================================================================

CDP_PORT = 9222
CDP_URL = f'http://127.0.0.1:{CDP_PORT}'

KNOWN_MODELS = [
    'Gemini 3.1 Pro (High)',
    'Gemini 3.1 Pro (Low)',
    'Gemini 3 Flash',
    'Claude Sonnet 4.6',
    'Claude Sonnet 4.6 (Thinking)',
    'Claude Opus 4.6 (Thinking)',
    'GPT-OSS 120B (Medium)',
]


# ============================================================================
# CDP Connection
# ============================================================================

def get_debuggable_targets():
    """Get list of CDP debuggable targets"""
    try:
        req = urllib.request.Request(f'{CDP_URL}/json')
        with urllib.request.urlopen(req, timeout=5) as resp:
            targets = json.loads(resp.read().decode())
            return targets
    except Exception as e:
        print(f'❌ Cannot connect to CDP on port {CDP_PORT}')
        print(f'   Error: {e}')
        print(f'   Make sure Antigravity is running with --remote-debugging-port={CDP_PORT}')
        return None


def find_editor_target(targets):
    """Find the main editor webview target"""
    # Look for the main editor page
    for target in targets:
        if target.get('type') == 'page':
            title = target.get('title', '')
            url = target.get('url', '')
            # Prefer the main workspace
            if 'workbench' in url.lower() or 'vscode' in url.lower() or 'antigravity' in title.lower():
                return target
            # Also try webview targets
            if 'webview' in url.lower():
                return target

    # Fallback: first page target
    for target in targets:
        if target.get('type') == 'page':
            return target

    return None


def cdp_evaluate(ws_url, script, timeout=5):
    """Connect to CDP and evaluate JavaScript in the page context"""
    try:
        ws = websocket.create_connection(ws_url, timeout=timeout)

        # Enable Runtime domain
        ws.send(json.dumps({'id': 1, 'method': 'Runtime.enable'}))
        ws.recv()  # Ack

        # Evaluate script
        ws.send(json.dumps({
            'id': 2,
            'method': 'Runtime.evaluate',
            'params': {
                'expression': script,
                'returnByValue': True,
                'awaitPromise': True,
            }
        }))

        # Wait for result
        while True:
            msg = json.loads(ws.recv())
            if msg.get('id') == 2:
                result = msg.get('result', {}).get('result', {})
                value = result.get('value')
                ws.close()
                return value

    except Exception as e:
        print(f'❌ CDP evaluation failed: {e}', file=sys.stderr)
        return None


# ============================================================================
# Model Operations (CDP DOM scraping)
# ============================================================================

def get_current_model(ws_url):
    """Get currently active model and conversation mode"""
    script = """
    (function() {
        let model = null;
        let mode = null;

        const allElements = document.querySelectorAll('p, span, div, button');

        for (const el of allElements) {
            const text = (el.innerText || el.textContent || '').trim();

            if (text.length < 4 || text.length > 50) continue;

            if (!model && /^(claude|gemini|gpt)/i.test(text) && 
                /(opus|sonnet|flash|pro|thinking|high|low|medium)/i.test(text)) {
                model = text;
            }

            if (!mode && /^(planning|fast)$/i.test(text)) {
                mode = text;
            }

            if (model && mode) break;
        }

        return { 
            model: model || 'Unknown',
            mode: mode || 'Unknown'
        };
    })()
    """
    return cdp_evaluate(ws_url, script)


def set_model(ws_url, target_model):
    """Switch AI model by simulating clicks on the model selector"""
    script = f"""
    (async function() {{
        const targetModel = {json.dumps(target_model)}.toLowerCase();

        // Find model button
        let modelButton = null;
        const modelKeywords = ['gemini', 'claude', 'gpt', 'opus', 'sonnet', 'flash', 'model'];
        const allElements = document.querySelectorAll('button, div[role="button"], p, span');

        for (const el of allElements) {{
            const text = (el.innerText || '').trim().toLowerCase();
            if (text.length < 3 || text.length > 60) continue;

            if (modelKeywords.some(k => text.includes(k))) {{
                const clickable = el.closest('button') || el.closest('[role="button"]') || el;
                modelButton = clickable;
                break;
            }}
        }}

        if (!modelButton) {{
            return {{ success: false, error: 'Model button not found in UI' }};
        }}

        // Click to open dropdown
        modelButton.click();
        await new Promise(r => setTimeout(r, 600));

        // Find candidates in dropdown
        let candidates = [];
        const getNorm = (el) => (el.innerText || el.textContent || '').trim().toLowerCase();

        // Try cursor-pointer items first
        const cursorPointerItems = document.querySelectorAll('[class*="cursor-pointer"]');
        for (const item of cursorPointerItems) {{
            const text = getNorm(item);
            if (text.length > 3 && text.length < 100 && 
                modelKeywords.some(k => text.includes(k))) {{
                candidates.push({{ el: item, text }});
            }}
        }}

        // Fallback: menu selectors
        if (candidates.length === 0) {{
            const menuSelectors = [
                '[role="listbox"] [role="option"]',
                '[role="menu"] [role="menuitem"]',
                '.monaco-list-row',
                '.action-item'
            ];
            for (const sel of menuSelectors) {{
                const items = document.querySelectorAll(sel);
                for (const item of items) {{
                    const text = getNorm(item);
                    if (text.length > 3 && text.length < 80) {{
                        candidates.push({{ el: item, text }});
                    }}
                }}
                if (candidates.length > 0) break;
            }}
        }}

        // Find best match
        let bestMatch = null;
        const targetParts = targetModel.split(/[^a-z0-9]+/i).filter(p => p.length > 1);

        for (const cand of candidates) {{
            if (cand.text === targetModel) {{ bestMatch = cand.el; break; }}
            const allPartsMatch = targetParts.every(part => cand.text.includes(part));
            if (allPartsMatch) {{ bestMatch = cand.el; break; }}
        }}

        if (bestMatch) {{
            bestMatch.scrollIntoView({{block: 'center'}});
            await new Promise(r => setTimeout(r, 100));
            bestMatch.click();
            return {{ success: true, selected: bestMatch.innerText }};
        }}

        // Close dropdown
        document.body.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Escape', bubbles: true }}));
        return {{ 
            success: false, 
            error: 'Model not found in dropdown',
            candidates: candidates.map(c => c.text)
        }};
    }})()
    """
    return cdp_evaluate(ws_url, script, timeout=10)


def set_mode(ws_url, target_mode):
    """Switch conversation mode (Planning/Fast)"""
    script = f"""
    (async function() {{
        const targetMode = {json.dumps(target_mode)}.toLowerCase();
        
        // Find mode toggle/button
        const allElements = document.querySelectorAll('button, div[role="button"], span, p');
        let modeButton = null;

        for (const el of allElements) {{
            const text = (el.innerText || '').trim().toLowerCase();
            if (/^(planning|fast)$/i.test(text)) {{
                const clickable = el.closest('button') || el.closest('[role="button"]') || el;
                modeButton = clickable;
                break;
            }}
        }}

        if (!modeButton) {{
            return {{ success: false, error: 'Mode button not found' }};
        }}

        // If current mode is already target, do nothing
        const currentMode = modeButton.innerText.trim().toLowerCase();
        if (currentMode === targetMode) {{
            return {{ success: true, message: 'Already in ' + targetMode + ' mode' }};
        }}

        // Click to toggle
        modeButton.click();
        await new Promise(r => setTimeout(r, 300));

        return {{ success: true, changed: true, from: currentMode, to: targetMode }};
    }})()
    """
    return cdp_evaluate(ws_url, script, timeout=5)


# ============================================================================
# Main
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description='Antigravity Model Switcher')
    parser.add_argument('--list', action='store_true', help='List available models')
    parser.add_argument('--set', type=str, help='Set AI model (e.g., "Gemini 3 Flash")')
    parser.add_argument('--mode', type=str, help='Set conversation mode (Planning/Fast)')
    parser.add_argument('--port', type=int, default=9222, help='CDP debug port')
    args = parser.parse_args()

    global CDP_PORT, CDP_URL
    CDP_PORT = args.port
    CDP_URL = f'http://127.0.0.1:{CDP_PORT}'

    # Get targets
    targets = get_debuggable_targets()
    if not targets:
        sys.exit(1)

    target = find_editor_target(targets)
    if not target:
        print('❌ No editor target found')
        print(f'   Available targets: {[t.get("title", "?") for t in targets]}')
        sys.exit(1)

    ws_url = target.get('webSocketDebuggerUrl')
    if not ws_url:
        print('❌ No WebSocket URL for target')
        sys.exit(1)

    print(f'🔗 Connected to: {target.get("title", "?")}')

    # List models
    if args.list:
        print('\n📋 Known models:')
        for m in KNOWN_MODELS:
            print(f'  • {m}')

        current = get_current_model(ws_url)
        if current:
            print(f'\n🎯 Current: {current.get("model", "?")} | Mode: {current.get("mode", "?")}')
        return

    # Set model
    if args.set:
        print(f'🔄 Switching to: {args.set}')
        result = set_model(ws_url, args.set)
        if result:
            if result.get('success'):
                print(f'✅ Switched to: {result.get("selected", args.set)}')
            else:
                print(f'❌ {result.get("error", "Failed")}')
                if 'candidates' in result:
                    print(f'   Available: {result["candidates"]}')
        else:
            print('❌ No response from CDP')
        return

    # Set mode
    if args.mode:
        print(f'🔄 Setting mode: {args.mode}')
        result = set_mode(ws_url, args.mode)
        if result:
            if result.get('success'):
                if result.get('changed'):
                    print(f'✅ Changed: {result.get("from")} → {result.get("to")}')
                else:
                    print(f'✅ {result.get("message", "Done")}')
            else:
                print(f'❌ {result.get("error", "Failed")}')
        return

    # Default: show current
    current = get_current_model(ws_url)
    if current:
        print(f'\n🤖 Model: {current.get("model", "Unknown")}')
        print(f'📝 Mode:  {current.get("mode", "Unknown")}')
    else:
        print('❌ Could not detect current model')


if __name__ == '__main__':
    main()
