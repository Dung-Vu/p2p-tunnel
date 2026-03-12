"use client";

import { useState } from "react";
import { TunnelProvider, useTunnel } from "./components/TunnelProvider";
import LoginPanel from "./components/LoginPanel";
import dynamic from "next/dynamic";

const TerminalView = dynamic(() => import("./components/TerminalView"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Initializing terminal...</span>
    </div>
  ),
});

const SystemMonitor = dynamic(() => import("./components/SystemMonitor"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Loading...</span>
    </div>
  ),
});

const FileExplorer = dynamic(() => import("./components/FileExplorer"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Loading...</span>
    </div>
  ),
});

const ProcessManager = dynamic(() => import("./components/ProcessManager"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Loading...</span>
    </div>
  ),
});

const ClipboardSync = dynamic(() => import("./components/ClipboardSync"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Loading...</span>
    </div>
  ),
});

const Settings = dynamic(() => import("./components/Settings"), {
  ssr: false,
  loading: () => (
    <div className="flex items-center justify-center h-full" style={{ color: "var(--text-dim)" }}>
      <span className="cyber-label animate-pulse-glow">Loading...</span>
    </div>
  ),
});

type Tab = "terminal" | "monitor" | "files" | "processes" | "clipboard" | "settings";

const TABS: { id: Tab; label: string; icon: string; color: string }[] = [
  { id: "terminal", label: "Terminal", icon: "⌨️", color: "var(--neon-green)" },
  { id: "files", label: "Files", icon: "📁", color: "var(--neon-yellow)" },
  { id: "processes", label: "Processes", icon: "⚡", color: "var(--neon-orange)" },
  { id: "monitor", label: "System", icon: "📊", color: "var(--neon-cyan)" },
  { id: "clipboard", label: "Clipboard", icon: "📋", color: "var(--neon-purple)" },
  { id: "settings", label: "Settings", icon: "⚙️", color: "var(--neon-pink)" },
];

function Dashboard() {
  const { status, serverInfo, disconnect } = useTunnel();
  const [activeTab, setActiveTab] = useState<Tab>("terminal");

  if (status !== "connected") {
    return <LoginPanel />;
  }

  const currentTab = TABS.find((t) => t.id === activeTab);

  return (
    <div className="h-screen flex flex-col" style={{ background: "var(--bg-deep)" }}>
      {/* Top bar */}
      <header
        className="flex items-center justify-between px-4 py-2"
        style={{ background: "var(--bg-card)", borderBottom: "1px solid var(--border-base)" }}
      >
        <div className="flex items-center gap-4">
          {/* Logo */}
          <div className="flex items-center gap-2 mr-2">
            <div
              className="w-2 h-2 rounded-full"
              style={{ background: "var(--neon-green)", boxShadow: "0 0 8px var(--neon-green)" }}
            />
            <span className="cyber-label text-glow-cyan hidden sm:inline" style={{ fontSize: "0.7rem" }}>
              TUNNEL
            </span>
          </div>

          {/* Tabs */}
          <nav className="flex gap-0.5 overflow-x-auto">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded transition-all whitespace-nowrap"
                style={{
                  fontFamily: "JetBrains Mono, monospace",
                  fontSize: "0.7rem",
                  fontWeight: 600,
                  textTransform: "uppercase",
                  letterSpacing: "0.05em",
                  background: activeTab === tab.id ? `color-mix(in srgb, ${tab.color} 12%, transparent)` : "transparent",
                  color: activeTab === tab.id ? tab.color : "var(--text-secondary)",
                  borderWidth: "1px",
                  borderStyle: activeTab === tab.id ? "solid" : "solid",
                  borderColor: activeTab === tab.id ? `color-mix(in srgb, ${tab.color} 30%, transparent)` : "transparent",
                  boxShadow: activeTab === tab.id ? `0 0 10px color-mix(in srgb, ${tab.color} 15%, transparent)` : "none",
                }}
              >
                <span>{tab.icon}</span>
                <span className="hidden md:inline">{tab.label}</span>
              </button>
            ))}
          </nav>
        </div>

        {/* Right side */}
        <div className="flex items-center gap-3">
          <div className="hidden lg:flex items-center gap-2" style={{ fontFamily: "JetBrains Mono, monospace", fontSize: "0.65rem" }}>
            <div
              className="w-1.5 h-1.5 rounded-full"
              style={{ background: "var(--neon-green)", boxShadow: "0 0 6px var(--neon-green)" }}
            />
            <span style={{ color: "var(--text-secondary)" }}>
              {(serverInfo?.hostname as string) || "server"}
            </span>
          </div>

          <button
            onClick={disconnect}
            className="cyber-btn cyber-btn-pink"
            style={{ fontSize: "0.65rem", padding: "0.35rem 0.75rem" }}
          >
            <span className="hidden sm:inline">Disconnect</span>
            <span className="sm:hidden">✕</span>
          </button>
        </div>
      </header>

      {/* Active tab indicator line */}
      <div className="h-px" style={{
        background: currentTab
          ? `linear-gradient(90deg, transparent, ${currentTab.color}, transparent)`
          : "var(--border-base)",
        opacity: 0.5,
      }} />

      {/* Content */}
      <main className="flex-1 min-h-0">
        {activeTab === "terminal" && <TerminalView />}
        {activeTab === "monitor" && <SystemMonitor />}
        {activeTab === "files" && <FileExplorer />}
        {activeTab === "processes" && <ProcessManager />}
        {activeTab === "clipboard" && <ClipboardSync />}
        {activeTab === "settings" && <Settings />}
      </main>
    </div>
  );
}

export default function Page() {
  return (
    <TunnelProvider>
      <Dashboard />
    </TunnelProvider>
  );
}
