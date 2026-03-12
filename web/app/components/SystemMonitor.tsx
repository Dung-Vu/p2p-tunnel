"use client";

import { useEffect, useState, useCallback } from "react";
import { useTunnel } from "./TunnelProvider";

interface SysInfo {
  hostname: string;
  os: string;
  arch: string;
  python: string;
  cwd: string;
  cpu_percent: number;
  cpu_count: number;
  memory_total: number;
  memory_used: number;
  memory_percent: number;
  disk_total: number;
  disk_used: number;
  disk_percent: number;
  uptime: number;
}

function fmtSize(b: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (b >= 1024 && i < units.length - 1) { b /= 1024; i++; }
  return `${b.toFixed(1)} ${units[i]}`;
}

function fmtTime(s: number): string {
  if (s < 60) return `${Math.floor(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
}

function NeonBar({ value, color, glowColor }: { value: number; color: string; glowColor: string }) {
  return (
    <div className="cyber-progress mt-2">
      <div
        className="cyber-progress-bar"
        style={{
          width: `${Math.min(value, 100)}%`,
          background: `linear-gradient(90deg, ${color}, color-mix(in srgb, ${color} 60%, white))`,
          boxShadow: `0 0 8px ${glowColor}`,
        }}
      />
    </div>
  );
}

function StatCard({ icon, label, value, sub, percent, color, glowClass }: {
  icon: string;
  label: string;
  value: string;
  sub?: string;
  percent?: number;
  color: string;
  glowClass: string;
}) {
  return (
    <div className={`cyber-card p-4 ${glowClass}`}>
      <div className="flex items-center gap-2 mb-3">
        <span className="text-lg">{icon}</span>
        <span className="cyber-label" style={{ color, fontSize: "0.65rem" }}>{label}</span>
      </div>
      <div className="text-2xl font-bold mb-1" style={{
        fontFamily: "JetBrains Mono, monospace",
        color,
        textShadow: `0 0 10px color-mix(in srgb, ${color} 40%, transparent)`,
      }}>
        {value}
      </div>
      {sub && <div className="text-xs mb-1" style={{ color: "var(--text-secondary)", fontFamily: "JetBrains Mono, monospace" }}>{sub}</div>}
      {percent !== undefined && <NeonBar value={percent} color={color} glowColor={`color-mix(in srgb, ${color} 30%, transparent)`} />}
    </div>
  );
}

export default function SystemMonitor() {
  const { send, subscribe } = useTunnel();
  const [info, setInfo] = useState<SysInfo | null>(null);

  const refresh = useCallback(() => { send("sysinfo"); }, [send]);

  useEffect(() => {
    return subscribe((msg) => {
      if (msg.action === "sysinfo_result") { setInfo(msg as unknown as SysInfo); }
    });
  }, [subscribe]);

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, 5000);
    return () => clearInterval(interval);
  }, [refresh]);

  if (!info) {
    return (
      <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
        <span className="cyber-label animate-pulse-glow">Loading system info...</span>
      </div>
    );
  }

  return (
    <div className="p-6 space-y-6 overflow-auto h-full">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <p className="cyber-label text-glow-cyan mb-1" style={{ fontSize: "0.65rem" }}>SYSTEM MONITOR</p>
          <h2 className="text-lg font-bold" style={{ fontFamily: "JetBrains Mono, monospace", color: "var(--text-primary)" }}>
            {info.hostname}
          </h2>
          <p className="text-xs mt-0.5" style={{ color: "var(--text-secondary)", fontFamily: "JetBrains Mono, monospace" }}>
            {info.os} · {info.arch} · Python {info.python}
          </p>
        </div>
        <button onClick={refresh} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.65rem" }}>
          ↻ Refresh
        </button>
      </div>

      {/* Stats grid */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <StatCard
          icon="⚡" label="CPU" value={`${info.cpu_percent.toFixed(1)}%`}
          sub={`${info.cpu_count} cores`} percent={info.cpu_percent}
          color={info.cpu_percent > 80 ? "var(--neon-pink)" : info.cpu_percent > 50 ? "var(--neon-yellow)" : "var(--neon-green)"}
          glowClass={info.cpu_percent > 80 ? "glow-pink" : info.cpu_percent > 50 ? "glow-yellow" : "glow-green"}
        />
        <StatCard
          icon="🧠" label="Memory" value={`${info.memory_percent.toFixed(1)}%`}
          sub={`${fmtSize(info.memory_used)} / ${fmtSize(info.memory_total)}`} percent={info.memory_percent}
          color={info.memory_percent > 80 ? "var(--neon-pink)" : "var(--neon-cyan)"}
          glowClass={info.memory_percent > 80 ? "glow-pink" : "glow-cyan"}
        />
        <StatCard
          icon="💾" label="Disk" value={`${info.disk_percent.toFixed(1)}%`}
          sub={`${fmtSize(info.disk_used)} / ${fmtSize(info.disk_total)}`} percent={info.disk_percent}
          color={info.disk_percent > 85 ? "var(--neon-pink)" : "var(--neon-orange)"}
          glowClass={info.disk_percent > 85 ? "glow-pink" : "glow-orange"}
        />
      </div>

      {/* System Details */}
      <div className="cyber-card" style={{ borderColor: "rgba(0, 229, 255, 0.15)" }}>
        <div className="px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)" }}>
          <span className="cyber-label text-glow-cyan" style={{ fontSize: "0.65rem" }}>SYSTEM DETAILS</span>
        </div>
        <div>
          {[
            ["Hostname", info.hostname, "var(--neon-cyan)"],
            ["OS", info.os, "var(--neon-green)"],
            ["Architecture", info.arch, "var(--neon-yellow)"],
            ["Python", info.python, "var(--neon-orange)"],
            ["Working Dir", info.cwd, "var(--neon-purple)"],
            ["Uptime", info.uptime ? fmtTime(info.uptime) : "N/A", "var(--neon-pink)"],
          ].map(([label, value, dotColor]) => (
            <div
              key={label as string}
              className="flex justify-between px-4 py-2.5"
              style={{ borderBottom: "1px solid var(--border-dim)" }}
            >
              <span className="flex items-center gap-2 text-sm" style={{ color: "var(--text-secondary)" }}>
                <span className="w-1.5 h-1.5 rounded-full" style={{ background: dotColor as string }} />
                {label as string}
              </span>
              <span className="text-sm" style={{ color: "var(--text-primary)", fontFamily: "JetBrains Mono, monospace" }}>
                {value as string}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
