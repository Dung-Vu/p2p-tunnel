"use client";

import { useEffect, useState, useCallback } from "react";
import { useTunnel } from "./TunnelProvider";

export default function Settings() {
  const { send, subscribe, serverInfo } = useTunnel();
  const [tfaEnabled, setTfaEnabled] = useState(false);
  const [tfaSecret, setTfaSecret] = useState<string | null>(null);
  const [tfaUri, setTfaUri] = useState<string | null>(null);
  const [backupCodes, setBackupCodes] = useState<string[]>([]);
  const [disableCode, setDisableCode] = useState("");
  const [message, setMessage] = useState<{ text: string; type: "ok" | "err" } | null>(null);

  const showMsg = (text: string, type: "ok" | "err" = "ok") => {
    setMessage({ text, type }); setTimeout(() => setMessage(null), 3000);
  };

  useEffect(() => {
    return subscribe((msg) => {
      switch (msg.action) {
        case "2fa_status_result": setTfaEnabled(msg.enabled as boolean); break;
        case "2fa_setup_result":
          setTfaSecret(msg.secret as string);
          setTfaUri(msg.uri as string);
          setBackupCodes(msg.backup_codes as string[]);
          setTfaEnabled(true);
          showMsg("2FA enabled — save backup codes!");
          break;
        case "2fa_disabled":
          setTfaEnabled(false); setTfaSecret(null); setTfaUri(null);
          setBackupCodes([]); setDisableCode("");
          showMsg("2FA disabled");
          break;
        case "2fa_result": if (msg.error) showMsg(msg.error as string, "err"); break;
      }
    });
  }, [subscribe]);

  useEffect(() => { send("2fa_status"); }, [send]);

  const handleSetup = useCallback(() => { send("2fa_setup"); }, [send]);
  const handleDisable = useCallback(() => {
    if (!disableCode.trim()) return;
    send("2fa_disable", { code: disableCode });
  }, [send, disableCode]);

  return (
    <div className="p-6 space-y-6 overflow-auto h-full max-w-2xl mx-auto">
      <p className="cyber-label text-glow-pink" style={{ fontSize: "0.65rem" }}>SETTINGS</p>

      {message && (
        <div className="px-4 py-2 rounded border border-dashed" style={{
          fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem",
          borderColor: message.type === "ok" ? "rgba(57, 255, 20, 0.4)" : "rgba(255, 45, 170, 0.4)",
          color: message.type === "ok" ? "var(--neon-green)" : "var(--neon-pink)",
          background: message.type === "ok" ? "rgba(57, 255, 20, 0.06)" : "rgba(255, 45, 170, 0.06)",
        }}>
          {message.type === "ok" ? "✓" : "⚠"} {message.text}
        </div>
      )}

      {/* Connection Info */}
      <div className="cyber-card glow-cyan">
        <div className="px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)" }}>
          <span className="cyber-label" style={{ color: "var(--neon-cyan)", fontSize: "0.65rem" }}>🔗 CONNECTION</span>
        </div>
        <div>
          {[
            ["Hostname", serverInfo?.hostname || "—", "var(--neon-cyan)"],
            ["OS", serverInfo?.os || "—", "var(--neon-green)"],
            ["Arch", serverInfo?.arch || "—", "var(--neon-yellow)"],
            ["Python", serverInfo?.python || "—", "var(--neon-orange)"],
            ["Encryption", "AES-256-GCM", "var(--neon-green)"],
          ].map(([label, value, dotColor]) => (
            <div key={label as string} className="flex justify-between px-4 py-2.5" style={{ borderBottom: "1px solid var(--border-dim)" }}>
              <span className="flex items-center gap-2 text-sm" style={{ color: "var(--text-secondary)" }}>
                <span className="w-1.5 h-1.5 rounded-full" style={{ background: dotColor as string }} />
                {label as string}
              </span>
              <span style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem", color: "var(--text-primary)" }}>
                {value as string}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* 2FA */}
      <div className={`cyber-card ${tfaEnabled ? "glow-green" : ""}`} style={{ borderColor: tfaEnabled ? "rgba(57, 255, 20, 0.25)" : "var(--border-base)" }}>
        <div className="flex items-center justify-between px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)" }}>
          <span className="cyber-label" style={{ color: "var(--neon-pink)", fontSize: "0.65rem" }}>🔐 TWO-FACTOR AUTH</span>
          <span className="px-2 py-0.5 rounded border" style={{
            fontFamily: "JetBrains Mono, monospace", fontSize: "0.6rem", textTransform: "uppercase",
            borderColor: tfaEnabled ? "rgba(57, 255, 20, 0.3)" : "var(--border-base)",
            color: tfaEnabled ? "var(--neon-green)" : "var(--text-secondary)",
            background: tfaEnabled ? "rgba(57, 255, 20, 0.08)" : "transparent",
          }}>
            {tfaEnabled ? "Enabled" : "Disabled"}
          </span>
        </div>

        <div className="p-4 space-y-4">
          {!tfaEnabled && !tfaSecret && (
            <div>
              <p className="text-sm mb-3" style={{ color: "var(--text-secondary)" }}>
                Add extra security with TOTP authenticator.
              </p>
              <button onClick={handleSetup} className="cyber-btn cyber-btn-green">Enable 2FA</button>
            </div>
          )}

          {tfaSecret && (
            <div className="space-y-4">
              <div>
                <label className="cyber-label block mb-2" style={{ fontSize: "0.6rem", color: "var(--neon-yellow)" }}>TOTP SECRET</label>
                <div className="flex items-center gap-2">
                  <code className="flex-1 px-3 py-2 rounded break-all" style={{
                    fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem",
                    background: "var(--bg-input)", border: "1px solid var(--border-base)", color: "var(--neon-cyan)",
                  }}>{tfaSecret}</code>
                  <button onClick={() => { navigator.clipboard.writeText(tfaSecret); showMsg("Copied!"); }}
                    className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem", padding: "0.35rem 0.5rem" }}>📋</button>
                </div>
              </div>

              {tfaUri && (
                <div>
                  <label className="cyber-label block mb-2" style={{ fontSize: "0.6rem", color: "var(--neon-yellow)" }}>OTP URI</label>
                  <code className="block px-3 py-2 rounded break-all" style={{
                    fontFamily: "JetBrains Mono, monospace", fontSize: "0.7rem",
                    background: "var(--bg-input)", border: "1px solid var(--border-base)", color: "var(--text-secondary)",
                  }}>{tfaUri}</code>
                </div>
              )}

              {backupCodes.length > 0 && (
                <div>
                  <label className="cyber-label block mb-2" style={{ fontSize: "0.6rem", color: "var(--neon-pink)" }}>
                    ⚠ BACKUP CODES — SAVE THESE!
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    {backupCodes.map((code, i) => (
                      <code key={i} className="px-3 py-1.5 rounded text-center" style={{
                        fontFamily: "JetBrains Mono, monospace", fontSize: "0.85rem",
                        background: "var(--bg-input)", border: "1px dashed rgba(255, 45, 170, 0.3)",
                        color: "var(--text-primary)",
                      }}>{code}</code>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {tfaEnabled && (
            <div className="pt-4" style={{ borderTop: "1px dashed var(--border-base)" }}>
              <label className="cyber-label block mb-2" style={{ fontSize: "0.6rem", color: "var(--neon-pink)" }}>
                DISABLE 2FA
              </label>
              <div className="flex gap-2">
                <input
                  type="text" value={disableCode} onChange={(e) => setDisableCode(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleDisable()}
                  placeholder="6-digit code"
                  className="cyber-input flex-1" style={{ fontSize: "0.8rem" }}
                />
                <button onClick={handleDisable} disabled={!disableCode.trim()} className="cyber-btn cyber-btn-pink">
                  Disable
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
