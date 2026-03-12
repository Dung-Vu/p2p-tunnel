"use client";

import { useEffect, useState, useCallback } from "react";
import { useTunnel } from "./TunnelProvider";

interface FileEntry {
  name: string;
  is_dir: boolean;
  size: number;
  modified: number;
}

function fmtSize(b: number): string {
  if (b === 0) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (b >= 1024 && i < units.length - 1) { b /= 1024; i++; }
  return `${b.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtDate(ts: number): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleDateString("en-GB", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export default function FileExplorer() {
  const { send, subscribe } = useTunnel();
  const [entries, setEntries] = useState<FileEntry[]>([]);
  const [currentPath, setCurrentPath] = useState("");
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<{ name: string; content: string } | null>(null);
  const [previewChunks, setPreviewChunks] = useState<string[]>([]);
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const navigate = useCallback((path: string) => {
    setLoading(true); setError(null); setPreview(null);
    send("fs_list", { path });
  }, [send]);

  useEffect(() => {
    return subscribe((msg) => {
      switch (msg.action) {
        case "fs_list_result":
          if (msg.error) setError(msg.error as string);
          else { setEntries(msg.entries as FileEntry[]); setCurrentPath(msg.path as string); }
          setLoading(false);
          break;
        case "fs_read_start": setPreviewChunks([]); break;
        case "fs_read_chunk": setPreviewChunks(prev => [...prev, atob(msg.data as string)]); break;
        case "fs_read_result": if (msg.error) setError(msg.error as string); break;
        case "fs_delete_result":
          if (msg.error) setError(msg.error as string);
          else navigate(currentPath);
          setDeleteTarget(null);
          break;
        case "fs_write_result":
          if (msg.error) setError(msg.error as string);
          else navigate(currentPath);
          break;
      }
    });
  }, [subscribe, navigate, currentPath]);

  useEffect(() => {
    if (previewChunks.length > 0) {
      setPreview(prev => ({ name: prev?.name || "file", content: previewChunks.join("") }));
    }
  }, [previewChunks]);

  useEffect(() => { navigate("."); }, [navigate]);

  const handleFileClick = (entry: FileEntry) => {
    if (entry.is_dir) navigate(currentPath ? `${currentPath}/${entry.name}` : entry.name);
    else if (entry.size < 512 * 1024) {
      setPreview({ name: entry.name, content: "Loading..." });
      send("fs_read", { path: `${currentPath}/${entry.name}` });
    }
  };

  const handleGoUp = () => navigate(currentPath.replace(/[\\/][^\\/]+$/, "") || ".");

  const handleUpload = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return;
      const buffer = await file.arrayBuffer();
      const base64 = btoa(new Uint8Array(buffer).reduce((s, b) => s + String.fromCharCode(b), ""));
      send("fs_write", { path: `${currentPath}/${file.name}`, data: base64 });
    };
    input.click();
  };

  const segments = currentPath.replace(/\\/g, "/").split("/").filter(Boolean);

  return (
    <div className="flex flex-col h-full overflow-hidden">
      {/* Toolbar */}
      <div className="flex items-center gap-2 px-4 py-2.5" style={{
        background: "var(--bg-card)",
        borderBottom: "1px dashed var(--border-base)",
      }}>
        <button onClick={handleGoUp} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem", padding: "0.3rem 0.6rem" }}>
          ⬆ UP
        </button>
        <button onClick={() => navigate(currentPath)} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem", padding: "0.3rem 0.6rem" }}>
          ↻
        </button>
        <button onClick={handleUpload} className="cyber-btn cyber-btn-green" style={{ fontSize: "0.6rem", padding: "0.3rem 0.6rem" }}>
          ⬆ UPLOAD
        </button>

        {/* Breadcrumb */}
        <div className="flex-1 flex items-center gap-1 overflow-hidden ml-2" style={{
          fontFamily: "JetBrains Mono, monospace",
          fontSize: "0.65rem",
          color: "var(--text-secondary)",
        }}>
          <button onClick={() => navigate(".")} className="hover:text-[var(--neon-cyan)] shrink-0">🏠</button>
          {segments.map((seg, i) => (
            <span key={i} className="flex items-center gap-1 shrink-0">
              <span style={{ color: "var(--text-dim)" }}>/</span>
              <button onClick={() => navigate(segments.slice(0, i + 1).join("/"))} className="hover:text-[var(--neon-cyan)] truncate max-w-[120px]">
                {seg}
              </button>
            </span>
          ))}
        </div>
      </div>

      {error && (
        <div className="mx-4 mt-2 px-3 py-2 border border-dashed rounded" style={{
          borderColor: "rgba(255, 45, 170, 0.4)", background: "rgba(255, 45, 170, 0.06)", color: "var(--neon-pink)",
          fontFamily: "JetBrains Mono, monospace", fontSize: "0.8rem",
        }}>
          ⚠ {error}
          <button onClick={() => setError(null)} className="ml-2 hover:text-white">✕</button>
        </div>
      )}

      {/* File list */}
      <div className="flex-1 overflow-auto">
        {loading ? (
          <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
            <span className="cyber-label animate-pulse-glow">Loading...</span>
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="sticky top-0" style={{ background: "var(--bg-card)", borderBottom: "1px dashed var(--border-base)" }}>
              <tr>
                <th className="text-left px-4 py-2 cyber-label" style={{ color: "var(--neon-yellow)", fontSize: "0.6rem" }}>Name</th>
                <th className="text-right px-4 py-2 cyber-label w-24" style={{ color: "var(--neon-yellow)", fontSize: "0.6rem" }}>Size</th>
                <th className="text-right px-4 py-2 cyber-label w-44 hidden md:table-cell" style={{ color: "var(--neon-yellow)", fontSize: "0.6rem" }}>Modified</th>
                <th className="w-12"></th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr
                  key={entry.name}
                  className="cursor-pointer transition-colors group"
                  style={{ borderBottom: "1px solid var(--border-dim)" }}
                  onClick={() => handleFileClick(entry)}
                  onMouseEnter={(e) => (e.currentTarget.style.background = "var(--bg-elevated)")}
                  onMouseLeave={(e) => (e.currentTarget.style.background = "transparent")}
                >
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2">
                      <span className="text-base">{entry.is_dir ? "📁" : "📄"}</span>
                      <span style={{
                        fontFamily: "JetBrains Mono, monospace",
                        color: entry.is_dir ? "var(--neon-cyan)" : "var(--text-primary)",
                        fontSize: "0.8rem",
                      }}>
                        {entry.name}
                      </span>
                    </div>
                  </td>
                  <td className="text-right px-4 py-2.5" style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                    {entry.is_dir ? "—" : fmtSize(entry.size)}
                  </td>
                  <td className="text-right px-4 py-2.5 hidden md:table-cell" style={{ fontSize: "0.75rem", color: "var(--text-secondary)" }}>
                    {fmtDate(entry.modified)}
                  </td>
                  <td className="text-right px-4 py-2.5">
                    <button
                      onClick={(e) => { e.stopPropagation(); setDeleteTarget(entry.name); }}
                      className="opacity-0 group-hover:opacity-100 px-2 py-1 text-xs rounded transition-all"
                      style={{ color: "var(--neon-pink)" }}
                    >
                      🗑
                    </button>
                  </td>
                </tr>
              ))}
              {entries.length === 0 && (
                <tr><td colSpan={4} className="text-center py-8" style={{ color: "var(--text-dim)" }}>Empty directory</td></tr>
              )}
            </tbody>
          </table>
        )}
      </div>

      {/* Delete Confirm */}
      {deleteTarget && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50">
          <div className="cyber-card p-6 max-w-sm w-full mx-4 glow-pink">
            <p className="cyber-label text-glow-pink mb-3" style={{ fontSize: "0.65rem" }}>⚠ CONFIRM DELETE</p>
            <p className="text-sm mb-4" style={{ color: "var(--text-secondary)" }}>
              Delete <span style={{ color: "var(--neon-pink)", fontFamily: "JetBrains Mono, monospace" }}>{deleteTarget}</span>?
            </p>
            <div className="flex gap-2 justify-end">
              <button onClick={() => setDeleteTarget(null)} className="cyber-btn cyber-btn-cyan" style={{ fontSize: "0.6rem" }}>Cancel</button>
              <button onClick={() => send("fs_delete", { path: `${currentPath}/${deleteTarget}` })} className="cyber-btn cyber-btn-pink" style={{ fontSize: "0.6rem" }}>Delete</button>
            </div>
          </div>
        </div>
      )}

      {/* Preview */}
      {preview && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50">
          <div className="w-full max-w-3xl max-h-[80vh] mx-4 flex flex-col cyber-card glow-cyan">
            <div className="flex items-center justify-between px-4 py-3" style={{ borderBottom: "1px dashed var(--border-base)", background: "var(--bg-elevated)" }}>
              <span className="cyber-label text-glow-cyan" style={{ fontSize: "0.65rem" }}>{preview.name}</span>
              <button onClick={() => setPreview(null)} className="text-[var(--text-secondary)] hover:text-white">✕</button>
            </div>
            <pre className="flex-1 overflow-auto p-4 text-sm whitespace-pre-wrap break-words" style={{
              fontFamily: "JetBrains Mono, monospace", color: "var(--text-primary)",
            }}>
              {preview.content}
            </pre>
          </div>
        </div>
      )}

      {/* Footer */}
      <div className="px-4 py-1.5" style={{
        background: "var(--bg-card)", borderTop: "1px dashed var(--border-base)",
        fontFamily: "JetBrains Mono, monospace", fontSize: "0.65rem", color: "var(--text-secondary)",
      }}>
        {entries.length} items · {currentPath || "/"}
      </div>
    </div>
  );
}
