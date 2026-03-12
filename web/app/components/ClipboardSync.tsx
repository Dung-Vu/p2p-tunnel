"use client";

import { useEffect, useState, useCallback } from "react";
import { useTunnel } from "./TunnelProvider";

export default function ClipboardSync() {
  const { send, subscribe } = useTunnel();
  const [remoteText, setRemoteText] = useState("");
  const [inputText, setInputText] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    return subscribe((msg) => {
      if (msg.action === "clipboard_result") {
        if (msg.success) setRemoteText(msg.text as string);
        else setStatus(`⚠ ${msg.error}`);
        setLoading(false);
      }
      if (msg.action === "clipboard_set_result") {
        if (msg.success) { setStatus("✓ Clipboard updated"); setRemoteText(inputText); }
        else setStatus(`⚠ ${msg.error}`);
        setLoading(false);
        setTimeout(() => setStatus(null), 2500);
      }
    });
  }, [subscribe, inputText]);

  const handleGet = useCallback(() => { setLoading(true); send("clipboard_get"); }, [send]);
  const handleSet = useCallback(() => { if (!inputText.trim()) return; setLoading(true); send("clipboard_set", { text: inputText }); }, [send, inputText]);

  const handleCopyLocal = useCallback(async () => {
    try { await navigator.clipboard.writeText(remoteText); setStatus("✓ Copied to local"); setTimeout(() => setStatus(null), 2000); }
    catch { setStatus("⚠ Browser clipboard denied"); setTimeout(() => setStatus(null), 2500); }
  }, [remoteText]);

  const handlePasteLocal = useCallback(async () => {
    try { setInputText(await navigator.clipboard.readText()); }
    catch { setStatus("⚠ Browser clipboard denied"); setTimeout(() => setStatus(null), 2500); }
  }, []);

  useEffect(() => { handleGet(); }, [handleGet]);

  return (
    <div className="p-6 space-y-6 overflow-auto h-full max-w-3xl mx-auto">
      <div className="flex items-center justify-between">
        <div>
          <p className="cyber-label text-glow-purple mb-1" style={{ fontSize: "0.65rem", color: "var(--neon-purple)", textShadow: "0 0 8px rgba(191, 90, 242, 0.4)" }}>CLIPBOARD SYNC</p>
        </div>
        {status && (
          <span className="px-3 py-1 rounded border border-dashed" style={{
            fontFamily: "JetBrains Mono, monospace", fontSize: "0.7rem",
            borderColor: status.startsWith("✓") ? "rgba(57, 255, 20, 0.4)" : "rgba(255, 45, 170, 0.4)",
            color: status.startsWith("✓") ? "var(--neon-green)" : "var(--neon-pink)",
            background: status.startsWith("✓") ? "rgba(57, 255, 20, 0.06)" : "rgba(255, 45, 170, 0.06)",
          }}>
            {status}
          </span>
        )}
      </div>

      {/* Remote clipboard */}
      <div className="cyber-card glow-cyan">
        <div className="flex items-center justify-between px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)" }}>
          <span className="cyber-label" style={{ color: "var(--neon-cyan)", fontSize: "0.65rem" }}>🖥 REMOTE CLIPBOARD</span>
          <div className="flex gap-2">
            <button onClick={handleGet} disabled={loading} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem", padding: "0.25rem 0.5rem" }}>
              {loading ? "..." : "↻ Refresh"}
            </button>
            <button onClick={handleCopyLocal} disabled={!remoteText} className="cyber-btn cyber-btn-green" style={{ fontSize: "0.6rem", padding: "0.25rem 0.5rem" }}>
              📥 Copy Local
            </button>
          </div>
        </div>
        <div className="p-4">
          <pre className="min-h-[60px] max-h-[200px] overflow-auto p-3 rounded whitespace-pre-wrap break-words" style={{
            fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem",
            background: "var(--bg-input)", border: "1px solid var(--border-dim)", color: "var(--text-primary)",
          }}>
            {remoteText || <span style={{ color: "var(--text-dim)", fontStyle: "italic" }}>Empty</span>}
          </pre>
        </div>
      </div>

      {/* Send to remote */}
      <div className="cyber-card glow-green">
        <div className="flex items-center justify-between px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)" }}>
          <span className="cyber-label" style={{ color: "var(--neon-green)", fontSize: "0.65rem" }}>✏️ SEND TO REMOTE</span>
          <div className="flex gap-2">
            <button onClick={handlePasteLocal} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem", padding: "0.25rem 0.5rem" }}>
              📋 Paste
            </button>
            <button onClick={handleSet} disabled={loading || !inputText.trim()} className="cyber-btn cyber-btn-green" style={{ fontSize: "0.6rem", padding: "0.25rem 0.5rem" }}>
              ⬆ Send
            </button>
          </div>
        </div>
        <div className="p-4">
          <textarea
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            placeholder="Type or paste text..."
            rows={4}
            className="cyber-input w-full resize-y"
            style={{ fontSize: "0.8rem" }}
          />
        </div>
      </div>
    </div>
  );
}
