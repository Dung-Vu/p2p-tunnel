"use client";

import { useEffect, useState, useCallback, useMemo } from "react";
import { useTunnel } from "./TunnelProvider";

interface Process { pid: number; name: string; cpu: number; memory: number; status: string; }
type SortKey = "cpu" | "memory" | "name" | "pid";

function fmtMem(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export default function ProcessManager() {
  const { send, subscribe } = useTunnel();
  const [processes, setProcesses] = useState<Process[]>([]);
  const [loading, setLoading] = useState(true);
  const [sortBy, setSortBy] = useState<SortKey>("memory");
  const [search, setSearch] = useState("");
  const [killTarget, setKillTarget] = useState<Process | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(() => { setLoading(true); send("processes", { sort: sortBy }); }, [send, sortBy]);

  useEffect(() => {
    return subscribe((msg) => {
      if (msg.action === "processes_result") { setProcesses(msg.processes as Process[]); setLoading(false); }
      if (msg.action === "kill_process_result") {
        if (msg.success) { setMessage(`PID ${msg.pid} terminated`); setTimeout(() => { setMessage(null); refresh(); }, 1500); }
        else { setMessage(`Error: ${msg.error}`); setTimeout(() => setMessage(null), 3000); }
        setKillTarget(null);
      }
    });
  }, [subscribe, refresh]);

  useEffect(() => { refresh(); const i = setInterval(refresh, 5000); return () => clearInterval(i); }, [refresh]);

  const filtered = useMemo(() => {
    const q = search.toLowerCase();
    return processes
      .filter((p) => !q || p.name.toLowerCase().includes(q) || String(p.pid).includes(q))
      .sort((a, b) => {
        if (sortBy === "cpu") return b.cpu - a.cpu;
        if (sortBy === "memory") return b.memory - a.memory;
        if (sortBy === "name") return a.name.localeCompare(b.name);
        return a.pid - b.pid;
      });
  }, [processes, search, sortBy]);

  const SortBtn = ({ k, label }: { k: SortKey; label: string }) => (
    <button
      onClick={() => setSortBy(k)}
      className="px-2 py-1 rounded transition-all"
      style={{
        fontFamily: "JetBrains Mono, monospace",
        fontSize: "0.6rem",
        fontWeight: 600,
        textTransform: "uppercase",
        letterSpacing: "0.05em",
        background: sortBy === k ? "rgba(255, 145, 0, 0.12)" : "transparent",
        color: sortBy === k ? "var(--neon-orange)" : "var(--text-secondary)",
        border: sortBy === k ? "1px solid rgba(255, 145, 0, 0.3)" : "1px solid transparent",
      }}
    >
      {label}
    </button>
  );

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Toolbar */}
      <div className="flex items-center gap-3 px-4 py-2.5" style={{
        background: "var(--bg-card)", borderBottom: "1px dashed var(--border-base)",
      }}>
        <div className="relative flex-1 max-w-xs">
          <input
            type="text" value={search} onChange={(e) => setSearch(e.target.value)}
            placeholder="Search..."
            className="cyber-input w-full pl-8" style={{ fontSize: "0.75rem", padding: "0.35rem 0.6rem 0.35rem 2rem" }}
          />
          <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-xs" style={{ color: "var(--text-dim)" }}>🔍</span>
        </div>
        <div className="flex items-center gap-0.5">
          <SortBtn k="memory" label="Mem" />
          <SortBtn k="cpu" label="CPU" />
          <SortBtn k="name" label="Name" />
          <SortBtn k="pid" label="PID" />
        </div>
        <button onClick={refresh} className="cyber-btn cyber-btn-cyan ml-auto" style={{ fontSize: "0.6rem", padding: "0.3rem 0.6rem" }}>↻</button>
      </div>

      {message && (
        <div className="mx-4 mt-2 px-3 py-2 border border-dashed rounded" style={{
          borderColor: "rgba(57, 255, 20, 0.4)", background: "rgba(57, 255, 20, 0.06)", color: "var(--neon-green)",
          fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem",
        }}>
          ✓ {message}
        </div>
      )}

      {/* Process list */}
      <div className="flex-1 overflow-auto">
        {loading && processes.length === 0 ? (
          <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
            <span className="cyber-label animate-pulse-glow">Loading processes...</span>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="sticky top-0" style={{ background: "var(--bg-card)", borderBottom: "1px dashed var(--border-base)" }}>
              <tr>
                <th className="text-left px-4 py-2 cyber-label w-20" style={{ color: "var(--neon-orange)", fontSize: "0.6rem" }}>PID</th>
                <th className="text-left px-4 py-2 cyber-label" style={{ color: "var(--neon-orange)", fontSize: "0.6rem" }}>Name</th>
                <th className="text-right px-4 py-2 cyber-label w-20" style={{ color: "var(--neon-orange)", fontSize: "0.6rem" }}>CPU %</th>
                <th className="text-right px-4 py-2 cyber-label w-24" style={{ color: "var(--neon-orange)", fontSize: "0.6rem" }}>Memory</th>
                <th className="text-right px-4 py-2 cyber-label w-20 hidden md:table-cell" style={{ color: "var(--neon-orange)", fontSize: "0.6rem" }}>Status</th>
                <th className="w-16"></th>
              </tr>
            </thead>
            <tbody>
              {filtered.slice(0, 100).map((p) => (
                <tr
                  key={p.pid} className="transition-colors group"
                  style={{ borderBottom: "1px solid var(--border-dim)" }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = "var(--bg-elevated)")}
                  onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
                >
                  <td className="px-4 py-2" style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.75rem", color: "var(--text-secondary)" }}>{p.pid}</td>
                  <td className="px-4 py-2 truncate max-w-[200px]" style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem", color: "var(--text-primary)" }}>{p.name}</td>
                  <td className="text-right px-4 py-2" style={{
                    fontFamily: "JetBrains Mono, monospace", fontSize: "0.75rem",
                    color: p.cpu > 50 ? "var(--neon-pink)" : p.cpu > 10 ? "var(--neon-yellow)" : "var(--text-secondary)",
                    textShadow: p.cpu > 50 ? "0 0 6px rgba(255, 45, 170, 0.4)" : "none",
                  }}>{p.cpu.toFixed(1)}%</td>
                  <td className="text-right px-4 py-2" style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.75rem", color: "var(--text-secondary)" }}>{fmtMem(p.memory)}</td>
                  <td className="text-right px-4 py-2 hidden md:table-cell">
                    <span className="px-1.5 py-0.5 rounded" style={{
                      fontFamily: "JetBrains Mono, monospace", fontSize: "0.6rem", textTransform: "uppercase",
                      background: p.status?.toLowerCase() === "running" ? "rgba(57, 255, 20, 0.08)" : "var(--bg-elevated)",
                      color: p.status?.toLowerCase() === "running" ? "var(--neon-green)" : "var(--text-secondary)",
                    }}>{p.status}</span>
                  </td>
                  <td className="text-right px-4 py-2">
                    <button
                      onClick={() => setKillTarget(p)}
                      className="opacity-0 group-hover:opacity-100 cyber-btn cyber-btn-pink transition-all"
                      style={{ fontSize: "0.55rem", padding: "0.2rem 0.5rem" }}
                    >Kill</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Kill Confirm */}
      {killTarget && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50">
          <div className="cyber-card p-6 max-w-sm w-full mx-4 glow-pink">
            <p className="cyber-label text-glow-pink mb-3" style={{ fontSize: "0.65rem" }}>⚠ KILL PROCESS</p>
            <p className="text-sm mb-4" style={{ color: "var(--text-secondary)" }}>
              Terminate <span style={{ color: "var(--neon-pink)", fontFamily: "JetBrains Mono, monospace" }}>{killTarget.name}</span> (PID {killTarget.pid})?
            </p>
            <div className="flex gap-2 justify-end">
              <button onClick={() => setKillTarget(null)} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem" }}>Cancel</button>
              <button onClick={() => send("kill_process", { pid: killTarget.pid })} className="cyber-btn cyber-btn-pink" style={{ fontSize: "0.6rem" }}>Kill</button>
            </div>
          </div>
        </div>
      )}

      {/* Footer */}
      <div className="px-4 py-1.5" style={{
        background: "var(--bg-card)", borderTop: "1px dashed var(--border-base)",
        fontFamily: "JetBrains Mono, monospace", fontSize: "0.65rem", color: "var(--text-secondary)",
      }}>
        {filtered.length} of {processes.length} processes · sort: {sortBy}
      </div>
    </div>
  );
}
