"use client";

import { useState, useEffect } from "react";
import { useTunnel, type ConnectionStatus } from "./TunnelProvider";

const STATUS_CONFIG: Record<ConnectionStatus, { color: string; glow: string; text: string }> = {
  disconnected: { color: "var(--neon-pink)", glow: "glow-pink", text: "DISCONNECTED" },
  connecting: { color: "var(--neon-yellow)", glow: "glow-yellow", text: "CONNECTING..." },
  authenticating: { color: "var(--neon-cyan)", glow: "glow-cyan", text: "AUTHENTICATING..." },
  connected: { color: "var(--neon-green)", glow: "glow-green", text: "CONNECTED" },
};

export default function LoginPanel() {
  const { status, connect, error } = useTunnel();
  const [url, setUrl] = useState("wss://mobile.bonstu.site");
  const [secret, setSecret] = useState("");
  const [remember, setRemember] = useState(true);

  // Hydrate from localStorage after mount (avoids SSR mismatch)
  useEffect(() => {
    const savedUrl = localStorage.getItem("tunnel_url");
    const savedSecret = localStorage.getItem("tunnel_secret");
    if (savedUrl) setUrl(savedUrl);
    if (savedSecret) setSecret(savedSecret);
  }, []);

  const handleConnect = () => {
    if (remember && typeof window !== "undefined") {
      localStorage.setItem("tunnel_url", url);
      localStorage.setItem("tunnel_secret", secret);
    }
    connect(url, secret);
  };

  const isLoading = status === "connecting" || status === "authenticating";
  const cfg = STATUS_CONFIG[status];

  return (
    <div className="min-h-screen flex items-center justify-center p-4" style={{ background: "var(--bg-deep)" }}>
      {/* Decorative scan lines overlay */}
      <div className="fixed inset-0 pointer-events-none opacity-[0.02]" style={{
        backgroundImage: "repeating-linear-gradient(0deg, transparent, transparent 2px, rgba(0,229,255,0.1) 2px, rgba(0,229,255,0.1) 4px)",
      }} />

      <div className="w-full max-w-md relative z-10">
        {/* Header */}
        <div className="text-center mb-8">
          <p className="cyber-label text-glow-cyan mb-3" style={{ fontSize: "0.7rem" }}>
            NETWORK PROTOCOL
          </p>
          <h1 className="cyber-heading text-3xl mb-2">
            <span className="text-[var(--text-primary)]">REMOTE </span>
            <span className="text-glow-green">ACCESS</span>
          </h1>
          <h2 className="cyber-heading text-xl text-glow-cyan mb-3">
            TUNNEL
          </h2>
          <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
            Secure WebSocket · End-to-end encrypted · P2P
          </p>
        </div>

        {/* Login Card */}
        <div className="cyber-card p-6" style={{ borderColor: "rgba(0, 229, 255, 0.2)" }}>
          {/* Section header */}
          <div className="mb-5">
            <p className="cyber-label text-glow-cyan mb-1">CONNECTION CONFIG</p>
            <div className="h-px" style={{ background: "linear-gradient(90deg, var(--neon-cyan), transparent)" }} />
          </div>

          {error && (
            <div className="mb-4 px-3 py-2 border border-dashed rounded" style={{
              borderColor: "rgba(255, 45, 170, 0.4)",
              background: "rgba(255, 45, 170, 0.06)",
              color: "var(--neon-pink)",
              fontFamily: "JetBrains Mono, monospace",
              fontSize: "0.8rem",
            }}>
              ⚠ {error}
            </div>
          )}

          <div className="space-y-4">
            {/* Server URL */}
            <div>
              <label className="cyber-label text-[var(--neon-yellow)] block mb-2">
                ⚡ Server URL
              </label>
              <input
                type="text"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder="wss://host.example.com"
                className="cyber-input w-full"
              />
            </div>

            {/* Secret Key */}
            <div>
              <label className="cyber-label text-[var(--neon-pink)] block mb-2">
                🔑 Secret Key
              </label>
              <input
                type="password"
                value={secret}
                onChange={(e) => setSecret(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleConnect()}
                placeholder="Enter your secret key..."
                className="cyber-input w-full"
              />
            </div>

            {/* Remember */}
            <label className="flex items-center gap-2 cursor-pointer group">
              <div
                className="w-4 h-4 border rounded flex items-center justify-center transition-all"
                style={{
                  borderColor: remember ? "var(--neon-cyan)" : "var(--border-base)",
                  background: remember ? "rgba(0, 229, 255, 0.15)" : "transparent",
                }}
              >
                {remember && <span className="text-[10px] text-[var(--neon-cyan)]">✓</span>}
              </div>
              <input
                type="checkbox"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
                className="hidden"
              />
              <span className="text-sm" style={{ color: "var(--text-secondary)" }}>
                Remember credentials
              </span>
            </label>

            {/* Connect button */}
            <button
              onClick={handleConnect}
              disabled={!url || !secret || isLoading}
              className="w-full py-3 font-bold rounded transition-all disabled:opacity-40 disabled:cursor-not-allowed cyber-heading text-sm"
              style={{
                background: isLoading
                  ? "rgba(255, 214, 0, 0.15)"
                  : "rgba(57, 255, 20, 0.15)",
                borderWidth: "1px",
                borderStyle: "solid",
                borderColor: isLoading
                  ? "rgba(255, 214, 0, 0.5)"
                  : "rgba(57, 255, 20, 0.5)",
                color: isLoading ? "var(--neon-yellow)" : "var(--neon-green)",
                boxShadow: isLoading
                  ? "0 0 20px rgba(255, 214, 0, 0.2)"
                  : "0 0 20px rgba(57, 255, 20, 0.2)",
              }}
            >
              {isLoading ? `▸ ${cfg.text}` : "▸ CONNECT"}
            </button>
          </div>

          {/* Status */}
          {status !== "disconnected" && (
            <div className="mt-4 text-center">
              <div className="inline-flex items-center gap-2 px-3 py-1.5 rounded border border-dashed" style={{
                borderColor: `color-mix(in srgb, ${cfg.color} 40%, transparent)`,
                background: `color-mix(in srgb, ${cfg.color} 8%, transparent)`,
              }}>
                <div
                  className="w-2 h-2 rounded-full animate-pulse-glow"
                  style={{ background: cfg.color, boxShadow: `0 0 8px ${cfg.color}` }}
                />
                <span className="cyber-label" style={{ color: cfg.color, fontSize: "0.65rem" }}>
                  {cfg.text}
                </span>
              </div>
            </div>
          )}
        </div>

        {/* Info box */}
        <div className="mt-6 cyber-card p-4" style={{ borderColor: "rgba(255, 214, 0, 0.15)" }}>
          <p className="text-xs" style={{ color: "var(--text-secondary)", fontFamily: "JetBrains Mono, monospace" }}>
            💡 <span style={{ color: "var(--neon-yellow)" }}>HMAC-SHA256</span> authentication · <span style={{ color: "var(--neon-cyan)" }}>AES-256-GCM</span> encryption · Cloudflare Tunnel relay
          </p>
        </div>
      </div>
    </div>
  );
}
