"use client";

import {
  createContext,
  useContext,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import type { ReactNode } from "react";

// ─── Types ──────────────────────────────────────────────────

export type ConnectionStatus = "disconnected" | "connecting" | "authenticating" | "connected";

interface TunnelMessage {
  action: string;
  [key: string]: unknown;
}

type MessageHandler = (msg: TunnelMessage) => void;

interface TunnelContextType {
  status: ConnectionStatus;
  connect: (url: string, secret: string) => void;
  disconnect: () => void;
  send: (action: string, data?: Record<string, unknown>) => void;
  subscribe: (handler: MessageHandler) => () => void;
  error: string | null;
  serverInfo: Record<string, unknown> | null;
}

// ─── Context ────────────────────────────────────────────────

const TunnelContext = createContext<TunnelContextType | null>(null);

export function useTunnel(): TunnelContextType {
  const ctx = useContext(TunnelContext);
  if (!ctx) throw new Error("useTunnel must be used within TunnelProvider");
  return ctx;
}

// ─── Provider ───────────────────────────────────────────────

export function TunnelProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<ConnectionStatus>("disconnected");
  const [error, setError] = useState<string | null>(null);
  const [serverInfo, setServerInfo] = useState<Record<string, unknown> | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const tokenRef = useRef<string | null>(null);
  const secretRef = useRef<string>("");
  const handlersRef = useRef<Set<MessageHandler>>(new Set());

  const dispatch = useCallback((msg: TunnelMessage) => {
    handlersRef.current.forEach((h) => h(msg));
  }, []);

  const subscribe = useCallback((handler: MessageHandler) => {
    handlersRef.current.add(handler);
    return () => {
      handlersRef.current.delete(handler);
    };
  }, []);

  const send = useCallback((action: string, data?: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN && tokenRef.current) {
      wsRef.current.send(
        JSON.stringify({ action, token: tokenRef.current, ...data })
      );
    }
  }, []);

  const disconnect = useCallback(() => {
    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }
    tokenRef.current = null;
    setStatus("disconnected");
  }, []);

  const connect = useCallback(
    (url: string, secret: string) => {
      disconnect();
      setError(null);
      setStatus("connecting");
      secretRef.current = secret;

      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        setStatus("authenticating");
      };

      ws.onmessage = (event: MessageEvent) => {
        const msg: TunnelMessage = JSON.parse(event.data as string);

        // Auth flow
        if (msg.action === "auth_challenge") {
          // HMAC-SHA256 response
          const challenge = msg.challenge as string;
          crypto.subtle
            .importKey(
              "raw",
              new TextEncoder().encode(secret),
              { name: "HMAC", hash: "SHA-256" },
              false,
              ["sign"]
            )
            .then((key) =>
              crypto.subtle.sign("HMAC", key, new TextEncoder().encode(challenge))
            )
            .then((sig) => {
              const hex = Array.from(new Uint8Array(sig))
                .map((b) => b.toString(16).padStart(2, "0"))
                .join("");
              ws.send(
                JSON.stringify({ action: "auth_response", response: hex })
              );
            });
          return;
        }

        if (msg.action === "auth_success") {
          tokenRef.current = msg.token as string;
          setStatus("connected");
          // Request server info
          ws.send(
            JSON.stringify({
              action: "sysinfo",
              token: tokenRef.current,
            })
          );
          return;
        }

        if (msg.action === "auth_error") {
          setError(msg.message as string);
          setStatus("disconnected");
          return;
        }

        if (msg.action === "sysinfo_result" && !serverInfo) {
          setServerInfo(msg as Record<string, unknown>);
        }

        if (msg.action === "server_shutdown") {
          setError(msg.message as string);
          setStatus("disconnected");
          return;
        }

        // Forward to subscribers
        dispatch(msg);
      };

      ws.onerror = () => {
        setError("Connection error");
        setStatus("disconnected");
      };

      ws.onclose = () => {
        setStatus("disconnected");
      };
    },
    [disconnect, dispatch, serverInfo]
  );

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      wsRef.current?.close();
    };
  }, []);

  return (
    <TunnelContext.Provider
      value={{ status, connect, disconnect, send, subscribe, error, serverInfo }}
    >
      {children}
    </TunnelContext.Provider>
  );
}
