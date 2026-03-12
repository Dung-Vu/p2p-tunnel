"use client";

import { useEffect, useRef, useCallback, useState } from "react";
import { useTunnel } from "./TunnelProvider";

// ─── Terminal Component ─────────────────────────────────────

export default function TerminalView() {
  const { status, send, subscribe } = useTunnel();
  const termRef = useRef<HTMLDivElement>(null);
  const xtermRef = useRef<import("@xterm/xterm").Terminal | null>(null);
  const fitRef = useRef<import("@xterm/addon-fit").FitAddon | null>(null);
  const [inputBuffer, setInputBuffer] = useState("");
  const inputRef = useRef("");
  const isStreamingRef = useRef(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const [cwd, setCwd] = useState("");

  // Initialize xterm
  useEffect(() => {
    if (!termRef.current) return;

    let cleanedUp = false;

    const initTerminal = async () => {
      const { Terminal } = await import("@xterm/xterm");
      const { FitAddon } = await import("@xterm/addon-fit");
      const { WebLinksAddon } = await import("@xterm/addon-web-links");

      if (cleanedUp) return;

      const term = new Terminal({
        cursorBlink: true,
        fontSize: 14,
        fontFamily: '"JetBrains Mono", "Fira Code", "Cascadia Code", monospace',
        theme: {
          background: "#0d1117",
          foreground: "#e6edf3",
          cursor: "#58a6ff",
          selectionBackground: "#264f78",
          black: "#484f58",
          red: "#ff7b72",
          green: "#3fb950",
          yellow: "#d29922",
          blue: "#58a6ff",
          magenta: "#bc8cff",
          cyan: "#39d353",
          white: "#b1bac4",
          brightBlack: "#6e7681",
          brightRed: "#ffa198",
          brightGreen: "#56d364",
          brightYellow: "#e3b341",
          brightBlue: "#79c0ff",
          brightMagenta: "#d2a8ff",
          brightCyan: "#56d364",
          brightWhite: "#f0f6fc",
        },
        allowProposedApi: true,
      });

      const fitAddon = new FitAddon();
      term.loadAddon(fitAddon);
      term.loadAddon(new WebLinksAddon());

      term.open(termRef.current!);
      fitAddon.fit();

      xtermRef.current = term;
      fitRef.current = fitAddon;

      // Welcome message
      term.writeln("\x1b[1;36m═══════════════════════════════════════\x1b[0m");
      term.writeln("\x1b[1;36m  🔧 Remote Access Tunnel — Web UI    \x1b[0m");
      term.writeln("\x1b[1;36m═══════════════════════════════════════\x1b[0m");
      term.writeln("");

      // Handle input
      term.onData((data: string) => {
        if (isStreamingRef.current) {
          // In streaming mode, send stdin directly
          send("shell_input", { data });
          return;
        }

        if (data === "\r") {
          // Enter
          term.writeln("");
          const cmd = inputRef.current.trim();
          if (cmd) {
            handleCommand(cmd);
          }
          inputRef.current = "";
          setInputBuffer("");
          if (!isStreamingRef.current) {
            writePrompt(term);
          }
        } else if (data === "\x7f" || data === "\b") {
          // Backspace
          if (inputRef.current.length > 0) {
            inputRef.current = inputRef.current.slice(0, -1);
            setInputBuffer(inputRef.current);
            term.write("\b \b");
          }
        } else if (data === "\x03") {
          // Ctrl+C
          if (isStreamingRef.current) {
            send("shell_kill", { signal: "terminate" });
          } else {
            inputRef.current = "";
            setInputBuffer("");
            term.writeln("^C");
            writePrompt(term);
          }
        } else if (data.charCodeAt(0) >= 32) {
          // Printable chars
          inputRef.current += data;
          setInputBuffer(inputRef.current);
          term.write(data);
        }
      });
    };

    initTerminal();

    // Resize handler
    const resizeObserver = new ResizeObserver(() => {
      fitRef.current?.fit();
    });
    if (termRef.current) {
      resizeObserver.observe(termRef.current);
    }

    return () => {
      cleanedUp = true;
      resizeObserver.disconnect();
      xtermRef.current?.dispose();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const writePrompt = useCallback((term: import("@xterm/xterm").Terminal) => {
    const cwdDisplay = cwd || "~";
    term.write(`\x1b[96m${cwdDisplay}\x1b[0m > `);
  }, [cwd]);

  // Handle incoming messages
  useEffect(() => {
    const term = xtermRef.current;
    if (!term) return;

    return subscribe((msg) => {
      switch (msg.action) {
        case "shell_result": {
          const stdout = msg.stdout as string;
          const stderr = msg.stderr as string;
          const code = msg.returncode as number;
          if (stdout) term.write(stdout.replace(/\n/g, "\r\n"));
          if (stderr) term.write(`\x1b[91m${stderr.replace(/\n/g, "\r\n")}\x1b[0m`);
          if (code !== 0) term.writeln(`\x1b[93m[exit: ${code}]\x1b[0m`);
          writePrompt(term);
          break;
        }

        case "stream_start":
          isStreamingRef.current = true;
          setIsStreaming(true);
          term.writeln(`\x1b[90m[PID ${msg.pid}]\x1b[0m`);
          break;

        case "stream_data": {
          const data = msg.data as string;
          const stream = msg.stream as string;
          if (stream === "stderr") {
            term.write(`\x1b[91m${data.replace(/\n/g, "\r\n")}\x1b[0m`);
          } else {
            term.write(data.replace(/\n/g, "\r\n"));
          }
          break;
        }

        case "stream_end":
          isStreamingRef.current = false;
          setIsStreaming(false);
          if ((msg.returncode as number) !== 0) {
            term.writeln(`\x1b[93m[exit: ${msg.returncode}]\x1b[0m`);
          }
          writePrompt(term);
          break;

        case "shell_killed":
          isStreamingRef.current = false;
          setIsStreaming(false);
          term.writeln(`\x1b[93m[${msg.message || "killed"}]\x1b[0m`);
          writePrompt(term);
          break;

        case "cd_result":
          if (msg.error) {
            term.writeln(`\x1b[91m${msg.error}\x1b[0m`);
          } else {
            setCwd(msg.cwd as string);
            term.writeln(`📂 ${msg.cwd}`);
          }
          writePrompt(term);
          break;

        case "stream_error":
        case "error":
          term.writeln(`\x1b[91m❌ ${msg.error || msg.message}\x1b[0m`);
          isStreamingRef.current = false;
          setIsStreaming(false);
          writePrompt(term);
          break;
      }
    });
  }, [subscribe, writePrompt]);

  // Show prompt when connected
  useEffect(() => {
    const term = xtermRef.current;
    if (term && status === "connected") {
      term.writeln("\x1b[32m✅ Connected to remote server\x1b[0m");
      term.writeln("");
      writePrompt(term);
    }
  }, [status, writePrompt]);

  const handleCommand = useCallback(
    (cmd: string) => {
      if (cmd.startsWith("!")) {
        send("shell_stream", { command: cmd.slice(1).trim() });
      } else if (cmd.startsWith("cd ")) {
        send("cd", { path: cmd.slice(3).trim() });
      } else {
        // Stream by default
        send("shell_stream", { command: cmd });
      }
    },
    [send]
  );

  return (
    <div className="flex flex-col h-full">
      {/* Status bar */}
      <div className="flex items-center gap-3 px-4 py-2 bg-[#161b22] border-b border-[#30363d] text-xs">
        <div className="flex items-center gap-1.5">
          <div
            className={`w-2 h-2 rounded-full ${
              isStreaming
                ? "bg-yellow-500 animate-pulse"
                : status === "connected"
                ? "bg-green-500"
                : "bg-red-500"
            }`}
          />
          <span className="text-[#8b949e]">
            {isStreaming ? "Running process..." : cwd || "Terminal"}
          </span>
        </div>
      </div>

      {/* Terminal */}
      <div
        ref={termRef}
        className="flex-1 min-h-0"
        style={{ padding: "8px", background: "#0d1117" }}
      />
    </div>
  );
}
