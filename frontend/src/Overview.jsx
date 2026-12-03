import { Link } from "react-router-dom";
import {
  formatAge,
  formatBytes,
  formatUptime,
  healthText,
  staleAgeOf,
  useLiveServers,
} from "./api";

/** staleAge: false when current, else seconds (or null for unknown age). */
function Meter({ label, pct, text, staleAge = false }) {
  const level = pct >= 90 ? "critical" : pct >= 75 ? "warning" : "";
  const stale = staleAge !== false;
  return (
    <div className="meter">
      <span className="label">{label}</span>
      <span className="bar">
        <i className={level} style={{ width: `${Math.min(pct, 100)}%` }} />
      </span>
      <span
        className={stale ? "value stale-value" : "value"}
        title={
          stale
            ? `采集器已停止上报，这个数字采集于 ${formatAge(staleAge)}`
            : undefined
        }
      >
        {text ?? `${pct.toFixed(0)}%`}
      </span>
    </div>
  );
}

function ServerCard({ server }) {
  // Only the disk figure can come from ingest; CPU/mem always come from Nezha.
  const diskStaleAge =
    server.storage_source === "ingest" ? staleAgeOf(server) : false;
  const card = (
    <Link
      to={`/server/${server.id}`}
      className={`card ${server.online ? "" : "offline"}`}
    >
      <div className="card-head">
        <span className={`dot ${server.health}`} />
        <span className="name">{server.name}</span>
        <span className={`badge ${server.health}`}>
          {healthText(server.health)}
        </span>
      </div>
      {server.online ? (
        <>
          <div className="meters">
            <Meter label="CPU" pct={server.cpu} />
            <Meter label="内存" pct={server.mem_pct} />
            <Meter label="磁盘" pct={server.disk_pct} staleAge={diskStaleAge} />
          </div>
          <div className="card-foot">
            <span>↓ {formatBytes(server.net_in, "/s")}</span>
            <span>↑ {formatBytes(server.net_out, "/s")}</span>
            <span>{server.temp != null ? `${server.temp.toFixed(0)}°C` : "—"}</span>
            <span>{formatUptime(server.uptime)}</span>
          </div>
        </>
      ) : (
        <div className="empty-hint">
          节点离线
          {server.last_active
            ? ` · 最后上报 ${new Date(server.last_active * 1000).toLocaleString("zh-CN")}`
            : ""}
        </div>
      )}
    </Link>
  );
  if (!server.has_capacity) return card;
  // Sibling link, never nested inside the card's <a>.
  return (
    <div className="card-wrap">
      {card}
      <Link className="cap-entry" to={"/capacity/" + server.id}>容量大屏</Link>
    </div>
  );
}

const GROUP_LABELS = { local: "本地设备", cloud: "云 VPS" };

export default function Overview() {
  const { servers, connected } = useLiveServers();

  if (!servers.length) {
    return <div className="loading">正在连接监控数据…</div>;
  }

  const online = servers.filter((s) => s.online).length;
  const counts = { ok: 0, warning: 0, critical: 0, offline: 0 };
  servers.forEach((s) => {
    counts[s.health] = (counts[s.health] || 0) + 1;
  });

  const groups = ["cloud", "local"].map((key) => ({
    key,
    label: GROUP_LABELS[key],
    items: servers.filter((s) => s.group === key),
  }));

  return (
    <>
      <div className="topbar">
        <div className="logo" aria-hidden="true">
          <img src="/logo.png" alt="" width="34" height="34" />
        </div>
        <h1>服务器监控中心</h1>
        <div className="spacer" />
        <div className="summary-chips">
          <span className="chip">
            在线 <b>{online}</b> / {servers.length}
          </span>
          <span className="chip">
            <span className="dot ok" /> 正常 <b>{counts.ok}</b>
          </span>
          <span className="chip">
            <span className="dot warning" /> 注意 <b>{counts.warning}</b>
          </span>
          <span className="chip">
            <span className="dot critical" /> 异常 <b>{counts.critical}</b>
          </span>
          <span className="chip">
            <span className="dot offline" /> 离线 <b>{counts.offline}</b>
          </span>
          <span className="chip">{connected ? "实时" : "轮询"}</span>
        </div>
      </div>

      {groups.map(
        (group) =>
          group.items.length > 0 && (
            <section key={group.key}>
              <div className="group-title">
                {group.label}（{group.items.length}）
              </div>
              <div className="grid">
                {group.items.map((server) => (
                  <ServerCard key={server.id} server={server} />
                ))}
              </div>
            </section>
          ),
      )}
    </>
  );
}
