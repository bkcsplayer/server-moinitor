import { useEffect, useRef, useState } from "react";

export function formatBytes(value, suffix = "") {
  let size = Math.max(Number(value) || 0, 0);
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let idx = 0;
  while (size >= 1024 && idx < units.length - 1) {
    size /= 1024;
    idx += 1;
  }
  const digits = idx === 0 ? 0 : 1;
  return `${size.toFixed(digits)} ${units[idx]}${suffix}`;
}

export function formatUptime(seconds) {
  const total = Math.max(Math.floor(Number(seconds) || 0), 0);
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return `${days} 天 ${hours} 小时`;
  if (hours > 0) return `${hours} 小时 ${minutes} 分`;
  return `${minutes} 分钟`;
}

export { formatAge, staleAgeOf } from "./staleness";

export function healthText(level) {
  return (
    { ok: "正常", warning: "注意", critical: "异常", offline: "离线" }[level] ||
    level
  );
}

/** Live server list via WebSocket with REST fallback polling. */
export function useLiveServers() {
  const [data, setData] = useState({ servers: [], updated_at: 0 });
  const [connected, setConnected] = useState(false);
  const wsRef = useRef(null);

  useEffect(() => {
    let closed = false;
    let pollTimer = null;

    const poll = async () => {
      try {
        const res = await fetch("/api/servers");
        if (res.ok) setData(await res.json());
      } catch {
        /* keep last data */
      }
    };

    const connect = () => {
      if (closed) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/api/live`);
      wsRef.current = ws;
      ws.onopen = () => {
        setConnected(true);
        if (pollTimer) {
          clearInterval(pollTimer);
          pollTimer = null;
        }
      };
      ws.onmessage = (event) => {
        try {
          setData(JSON.parse(event.data));
        } catch {
          /* ignore malformed frame */
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (!closed) {
          if (!pollTimer) pollTimer = setInterval(poll, 10000);
          setTimeout(connect, 5000);
        }
      };
      ws.onerror = () => ws.close();
    };

    poll();
    connect();
    return () => {
      closed = true;
      if (pollTimer) clearInterval(pollTimer);
      wsRef.current?.close();
    };
  }, []);

  return { ...data, connected };
}

export async function fetchDetail(id) {
  const res = await fetch(`/api/servers/${id}`);
  if (!res.ok) throw new Error(`detail ${res.status}`);
  return res.json();
}

export async function fetchHistory(id, hours) {
  const res = await fetch(`/api/servers/${id}/history?hours=${hours}`);
  if (!res.ok) throw new Error(`history ${res.status}`);
  return res.json();
}

/** Capacity page document; null when the node has no capacity data (404). */
export async function fetchCapacity(id) {
  const res = await fetch(`/api/servers/${id}/capacity`);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`capacity ${res.status}`);
  return res.json();
}

export async function enqueueAction(serverId, action, target = null) {
  const res = await fetch(`/api/servers/${serverId}/actions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, target, confirm: true }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail || `action ${res.status}`);
  }
  return body;
}

export async function fetchActions(serverId) {
  const res = await fetch(`/api/servers/${serverId}/actions`);
  if (!res.ok) throw new Error(`actions ${res.status}`);
  return res.json();
}
