import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  fetchDetail,
  fetchHistory,
  formatAge,
  formatBytes,
  healthText,
  staleAgeOf,
  useLiveServers,
  enqueueAction,
} from "./api";
import {
  Chart,
  gaugeOption,
  lineOption,
  ringOption,
  sparkOption,
} from "./charts";
import {
  IconCheck,
  IconDocker,
  IconGpu,
  IconHdd,
  IconLan,
  IconPool,
  IconWifi,
  metricIcon,
  serviceIcon,
  tabIcon,
} from "./icons";

const COLORS = {
  ok: "#35d07f",
  warning: "#f5b83d",
  critical: "#f0564a",
  offline: "#5b6b85",
};

function healthScore(server) {
  if (!server.online) return 0;
  let score = 100;
  score -= Math.max(server.cpu - 60, 0) * 0.5;
  score -= Math.max(server.mem_pct - 70, 0) * 0.6;
  score -= Math.max(server.disk_pct - 80, 0) * 1.2;
  if (server.temp) score -= Math.max(server.temp - 65, 0) * 0.8;
  return Math.max(Math.round(score), 5);
}

function deviceImage(server) {
  const key = server.key || "";
  // Real-device photos (most specific keys first).
  if (key.includes("m910q")) return "/devices/device-m910q.jpg";
  if (key.includes("cm5")) return "/devices/device-cm5.jpg";
  if (key.includes("n305")) return "/devices/device-n305.jpg";
  if (key.includes("j4125") || key.includes("azw")) return "/devices/device-j4125.jpg";
  // B550 PVE stack: the dockerhost VM looks like the 3090 tower, the PVE host like a cloud server.
  if (key.includes("dockerhost")) return "/devices/device-windows.png";
  if (key.includes("b550")) return "/devices/device-cloud.png";
  if (key.includes("syno") || key.includes("nas")) return "/devices/device-nas.png";
  if (key.includes("win") || key.includes("3090")) return "/devices/device-windows.png";
  if (key.includes("orin") || key.includes("jetson") || key.includes("nvidia")) {
    return "/devices/device-jetson.png";
  }
  if (key.includes("rpi") || key.includes("pi")) {
    return "/devices/device-pi.png";
  }
  if (key.startsWith("vps-") || server.group === "cloud") {
    return "/devices/device-cloud.png";
  }
  return "/devices/device-minipc.png";
}

function formatClockUptime(seconds) {
  const total = Math.max(Math.floor(Number(seconds) || 0), 0);
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const hh = String(hours).padStart(2, "0");
  const mm = String(minutes).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  if (days > 0) return `${days} 天 ${hh}:${mm}:${ss}`;
  return `${hh}:${mm}:${ss}`;
}

function bootStartedAt(server) {
  if (server.boot_time) {
    return new Date(server.boot_time * 1000).toLocaleString("zh-CN");
  }
  if (server.online && server.uptime) {
    return new Date(Date.now() - server.uptime * 1000).toLocaleString("zh-CN");
  }
  return "—";
}

function storageFromIngest(ingest, server) {
  const pools = ingest?.pools || [];
  const summary = ingest?.storage_summary;
  if (pools.length) {
    const total = summary?.total_bytes ?? pools.reduce((s, p) => s + (p.total_bytes || 0), 0);
    const used = summary?.used_bytes ?? pools.reduce((s, p) => s + (p.used_bytes || 0), 0);
    const pct = total > 0 ? (used * 100) / total : 0;
    // Age rides along with the figures so every consumer marks them the same
    // way: false when current, else seconds (null = stale, age unknown).
    return { pools, total, used, pct, source: "pools", staleAge: staleAgeOf(server) };
  }
  return {
    pools: [],
    total: server.disk_total || 0,
    used: server.disk_used || 0,
    pct: server.disk_pct || 0,
    source: "nezha",
    // Usually Nezha's own figures, which have their own freshness signal
    // (last_active). But the backend also overwrites disk_* from an ingest
    // storage_summary even when pools is empty -- then these numbers ARE ingest
    // data and go stale with it. storage_source is what tells the two apart.
    staleAge: server.storage_source === "ingest" ? staleAgeOf(server) : false,
  };
}

const TABS = [
  { id: "overview", label: "总览" },
  { id: "storage", label: "存储" },
  { id: "network", label: "网络" },
  { id: "compute", label: "计算" },
  { id: "logs", label: "日志" },
  { id: "settings", label: "设置" },
];

export default function Detail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const serverId = Number(id);
  const { servers } = useLiveServers();
  const live = servers.find((s) => s.id === serverId);

  const [detail, setDetail] = useState(null);
  const [points, setPoints] = useState([]);
  const [tab, setTab] = useState("storage");
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") navigate("/");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);

  useEffect(() => {
    let stop = false;
    const load = () =>
      fetchDetail(serverId)
        .then((d) => !stop && setDetail(d))
        .catch(() => {});
    load();
    const timer = setInterval(load, 30000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [serverId]);

  useEffect(() => {
    let stop = false;
    const load = () =>
      fetchHistory(serverId, 1)
        .then((d) => !stop && setPoints(d.points || []))
        .catch(() => {});
    load();
    const timer = setInterval(load, 20000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [serverId]);

  const server = live || detail;
  const ingest = detail?.ingest;

  const cpuSpark = useMemo(() => sparkOption(points, "cpu", "#3da5f5"), [points]);
  const memSpark = useMemo(() => sparkOption(points, "mem", "#35d07f"), [points]);
  const netSpark = useMemo(() => sparkOption(points, "net_in", "#3da5f5"), [points]);
  const tempSpark = useMemo(() => sparkOption(points, "temp", "#f5b83d"), [points]);
  const netHistory = useMemo(
    () =>
      lineOption(
        points,
        [
          { name: "下行", key: "net_in", color: "#3da5f5" },
          { name: "上行", key: "net_out", color: "#f5b83d" },
        ],
        { unit: "bytes" },
      ),
    [points],
  );
  const cpuHistory = useMemo(
    () =>
      lineOption(
        points,
        [
          { name: "CPU", key: "cpu", color: "#3da5f5" },
          { name: "内存", key: "mem", color: "#35d07f" },
        ],
        { max: 100 },
      ),
    [points],
  );

  if (!server) {
    return (
      <div className="tablet-stage" onClick={() => navigate("/")}>
        <div className="tablet-shell" onClick={(e) => e.stopPropagation()}>
          <div className="tablet-screen loading-pad">加载中…</div>
        </div>
      </div>
    );
  }

  const storage = storageFromIngest(ingest, server);
  const score = healthScore({ ...server, disk_pct: storage.pct });
  const scoreColor =
    score >= 80 ? COLORS.ok : score >= 55 ? COLORS.warning : COLORS.critical;
  const hasTemp = points.some((p) => p.temp != null);
  const containers = ingest?.containers || [];
  const runningContainers = containers.filter((c) => c.state === "running").length;
  const services = ingest?.services || [];
  const disks = ingest?.disks || [];
  const ifaces = ingest?.network || [];
  const logs = ingest?.logs || [];
  const sys = ingest?.system || {};
  const storageOk = server.online && storage.pct < 90;
  const clock = now.toLocaleString("zh-CN", { hour12: false });
  const clockShort = now.toLocaleTimeString("zh-CN", { hour12: false }).slice(0, 5);

  const onTab = (id) => {
    if (id === "overview") {
      navigate("/");
      return;
    }
    setTab(id);
  };

  return (
    <div className="tablet-stage" onClick={() => navigate("/")}>
      <button
        type="button"
        className="tablet-close"
        onClick={() => navigate("/")}
        aria-label="关闭详情"
      >
        ×
      </button>

      <div
        className="tablet-shell"
        role="dialog"
        aria-modal="true"
        aria-label={server.name}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="tablet-bezel">
          <div className="tablet-camera" aria-hidden="true" />
          <div className="tablet-screen">
            <header className="pad-topbar">
              <div className="pad-title">
                <span className="pad-name">{server.name}</span>
                <span className={`dot ${server.health}`} />
              </div>
              <div className="pad-clock">{clock}</div>
              <div className="pad-status-icons">
                <span className="pad-status-chip" title={server.online ? "在线" : "离线"}>
                  {server.online ? <IconLan /> : <IconWifi />}
                  <em>{server.online ? "LAN" : "OFF"}</em>
                </span>
                <span className="pad-status-chip muted">{clockShort}</span>
              </div>
            </header>

            {tab === "storage" && (
              <CockpitBody
                server={server}
                serverId={serverId}
                score={score}
                scoreColor={scoreColor}
                storage={storage}
                storageOk={storageOk}
                disks={disks}
                containers={containers}
                runningContainers={runningContainers}
                services={services}
                runtimes={ingest?.runtimes || []}
                capabilities={ingest?.capabilities || {}}
                recentActions={detail?.actions || []}
                pendingActions={detail?.pending_actions || 0}
                onActionQueued={() =>
                  fetchDetail(serverId).then(setDetail).catch(() => {})
                }
                cpuSpark={cpuSpark}
                memSpark={memSpark}
                netSpark={netSpark}
                tempSpark={tempSpark}
                hasTemp={hasTemp}
                gpu={ingest?.gpu}
              />
            )}
            {tab === "network" && (
              <NetworkTab
                server={server}
                ifaces={ifaces}
                netHistory={netHistory}
              />
            )}
            {tab === "compute" && (
              <ComputeTab
                server={server}
                serverId={serverId}
                sys={sys}
                gpu={ingest?.gpu}
                containers={containers}
                services={services}
                runtimes={ingest?.runtimes || []}
                cpuHistory={cpuHistory}
                onActionQueued={() =>
                  fetchDetail(serverId).then(setDetail).catch(() => {})
                }
              />
            )}
            {tab === "logs" && (
              <LogsTab logs={logs} ingest={ingest} server={server} />
            )}
            {tab === "settings" && (
              <SettingsTab server={server} sys={sys} ingest={ingest} storage={storage} />
            )}

            <nav className="pad-bottom" aria-label="详情导航">
              {TABS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`pad-tab ${tab === item.id ? "active" : ""}`}
                  onClick={() => onTab(item.id)}
                >
                  <span className="pad-tab-icon" aria-hidden="true">
                    {tabIcon(item.id)}
                  </span>
                  <span>{item.label}</span>
                </button>
              ))}
            </nav>
          </div>
        </div>
      </div>

      <p className="tablet-hint">点击外侧空白或按 Esc 返回总览</p>
    </div>
  );
}

function CockpitBody({
  server,
  serverId,
  score,
  scoreColor,
  storage,
  storageOk,
  disks,
  containers,
  runningContainers,
  services,
  runtimes,
  capabilities,
  recentActions,
  pendingActions,
  onActionQueued,
  cpuSpark,
  memSpark,
  netSpark,
  tempSpark,
  hasTemp,
  gpu,
}) {
  return (
    <div className="pad-body">
      <aside className="pad-left">
        <div className="device-hero compact">
          <img src={deviceImage(server)} alt="" className="device-img" />
        </div>
        <Chart
          option={gaugeOption(score, scoreColor, healthText(server.health))}
          className="chart-box gauge-box"
        />
        <div className="uptime-block">
          <div className="uptime-value">{formatClockUptime(server.uptime)}</div>
          <div className="uptime-sub">开机于 {bootStartedAt(server)}</div>
        </div>
        <div className="check-list">
          <CheckRow label="系统" ok={server.online} />
          <CheckRow label="存储" ok={storageOk} />
          <CheckRow label="网络" ok={server.online} />
          <CheckRow label="安全" ok={server.online} />
        </div>
        <ActionPanel
          server={server}
          serverId={serverId}
          capabilities={capabilities}
          pendingActions={pendingActions}
          recentActions={recentActions}
          onQueued={onActionQueued}
        />
      </aside>

      <section className="pad-mid">
        <MetricCard
          kind="cpu"
          title="CPU 使用率"
          value={`${server.cpu.toFixed(0)}%`}
          sub={server.cpu_model ? server.cpu_model.split(",")[0].slice(0, 36) : "—"}
          spark={cpuSpark}
        />
        <MetricCard
          kind="mem"
          title="内存使用率"
          value={`${server.mem_pct.toFixed(0)}%`}
          sub={`${formatBytes(server.mem_used)} / ${formatBytes(server.mem_total)}`}
          spark={memSpark}
        />
        <MetricCard
          kind="net"
          title="网络速率"
          value={`↓ ${formatBytes(server.net_in, "/s")}  ↑ ${formatBytes(server.net_out, "/s")}`}
          valueClass="metric-value-sm"
          sub={`累计 ↓ ${formatBytes(server.transfer_in)} · ↑ ${formatBytes(server.transfer_out)}`}
          spark={netSpark}
        />
        <MetricCard
          kind="temp"
          title="系统温度"
          value={
            server.temp != null
              ? `${server.temp.toFixed(0)}°C`
              : gpu?.temp != null
                ? `GPU ${gpu.temp}°C`
                : "—"
          }
          sub={`负载 ${server.load1?.toFixed(2)} / ${server.load5?.toFixed(2)} / ${server.load15?.toFixed(2)}`}
          spark={hasTemp ? tempSpark : sparkOption([], "temp", "#f5b83d")}
        />
        <RuntimePanel
          serverId={serverId}
          runtimes={runtimes}
          online={server.online}
          onQueued={onActionQueued}
          compact
        />
      </section>

      <aside className="pad-right">
        <div className="pad-card">
          <h3>
            <IconPool />
            <span>
              存储池
              {storage.pools.length > 0 ? ` · ${storage.pools.length} 个` : ""}
            </span>
            {storage.staleAge !== false && (
              <span className="badge stale" title="采集器已停止上报，以下存储数字是这个时间点的快照">
                {formatAge(storage.staleAge)}
              </span>
            )}
          </h3>
          <div className="storage-row">
            <Chart
              option={ringOption(
                storage.pct,
                storage.pct >= 90 ? COLORS.critical : "#3da5f5",
                "已用",
              )}
              className="chart-box storage-ring"
            />
            <div className="storage-meta">
              <div className="storage-size">
                <span
                  className={storage.staleAge !== false ? "stale-value" : undefined}
                  title={
                    storage.staleAge !== false
                      ? `采集于 ${formatAge(storage.staleAge)}，不是当前值`
                      : undefined
                  }
                >
                  {formatBytes(storage.used)} / {formatBytes(storage.total)}
                </span>
              </div>
              <div className="storage-type">
                {storage.source === "pools"
                  ? "深度采集汇总"
                  : server.group === "local"
                    ? "哪吒磁盘总量"
                    : "云盘"}
              </div>
              <span className={`badge ${storageOk ? "ok" : "critical"}`}>
                {storageOk ? "正常" : "异常"}
              </span>
            </div>
          </div>
          {storage.pools.length > 0 && (
            <div className="pool-list">
              {storage.pools.map((pool) => (
                <div className="pool-row" key={pool.name}>
                  <div className="pool-head">
                    <strong>{pool.name}</strong>
                    <span>{pool.used_pct}%</span>
                  </div>
                  <div className="pool-bar">
                    <i style={{ width: `${Math.min(pool.used_pct || 0, 100)}%` }} />
                  </div>
                  <div className="pool-meta">
                    {pool.used} / {pool.size}
                    {pool.fstype ? ` · ${pool.fstype}` : ""}
                    {pool.label ? ` · ${pool.label}` : ""}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="pad-card">
          <h3>
            <IconHdd size={16} />
            <span>硬盘列表 · {disks.length || 0}</span>
          </h3>
          <DiskBay disks={disks} />
        </div>

        <div className="pad-card">
          <h3>
            <IconDocker size={16} />
            <span>服务状态</span>
          </h3>
          <div className="svc-summary">
            {containers.length > 0 && (
              <div className="svc-chip">
                <span className="svc-icon">
                  <IconDocker />
                </span>
                <div className="svc-text">
                  <strong>Docker</strong>
                  <small>
                    {runningContainers}/{containers.length} 个容器
                  </small>
                </div>
                <span className={`badge ${runningContainers ? "ok" : "warning"}`}>
                  运行中
                </span>
              </div>
            )}
            {services.slice(0, 5).map((svc) => (
              <div className="svc-chip" key={svc.name}>
                <span className={`svc-icon ${svc.active ? "ok" : "bad"}`}>
                  {serviceIcon(svc.name)}
                </span>
                <div className="svc-text">
                  <strong>{prettyService(svc.name)}</strong>
                  <small>{svc.state || (svc.active ? "active" : "stopped")}</small>
                </div>
                <span className={`badge ${svc.active ? "ok" : "critical"}`}>
                  {svc.active ? "正常" : "停止"}
                </span>
              </div>
            ))}
            {gpu && (
              <div className="svc-chip">
                <span className="svc-icon ok">
                  <IconGpu />
                </span>
                <div className="svc-text">
                  <strong>{gpu.name}</strong>
                  <small>
                    {gpu.util_pct}% · {gpu.temp}°C · {gpu.mem_used}/{gpu.mem_total}
                  </small>
                </div>
                <span className="badge ok">GPU</span>
              </div>
            )}
            {!containers.length && !services.length && !gpu && (
              <div className="empty-hint">深度采集未就绪</div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}

function NetworkTab({ server, ifaces, netHistory }) {
  return (
    <div className="pad-tab-page">
      <div className="pad-card">
        <h3>
          <IconLan size={16} />
          <span>实时速率</span>
        </h3>
        <div className="stat-grid">
          <div>
            <div className="metric-title">下行</div>
            <div className="metric-value metric-value-sm">
              {formatBytes(server.net_in, "/s")}
            </div>
          </div>
          <div>
            <div className="metric-title">上行</div>
            <div className="metric-value metric-value-sm">
              {formatBytes(server.net_out, "/s")}
            </div>
          </div>
          <div>
            <div className="metric-title">累计下行</div>
            <div className="metric-value metric-value-sm">
              {formatBytes(server.transfer_in)}
            </div>
          </div>
          <div>
            <div className="metric-title">累计上行</div>
            <div className="metric-value metric-value-sm">
              {formatBytes(server.transfer_out)}
            </div>
          </div>
          <div>
            <div className="metric-title">TCP / UDP</div>
            <div className="metric-value metric-value-sm">
              {server.tcp} / {server.udp}
            </div>
          </div>
        </div>
      </div>
      <div className="pad-card">
        <h3>
          <IconWifi size={16} />
          <span>近 1 小时流量曲线</span>
        </h3>
        <Chart option={netHistory} className="chart-box tall" />
      </div>
      <div className="pad-card">
        <h3>
          <IconLan size={16} />
          <span>网卡 / 接口</span>
        </h3>
        {ifaces.length ? (
          <table className="data">
            <thead>
              <tr>
                <th>接口</th>
                <th>接收</th>
                <th>发送</th>
                <th>链路</th>
              </tr>
            </thead>
            <tbody>
              {ifaces.map((iface) => (
                <tr key={iface.name}>
                  <td>{iface.name}</td>
                  <td>{iface.rx || formatBytes(iface.rx_bytes)}</td>
                  <td>{iface.tx || formatBytes(iface.tx_bytes)}</td>
                  <td>{iface.link || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="empty-hint">等待采集器上报网卡明细…</div>
        )}
      </div>
    </div>
  );
}

function ComputeTab({
  server,
  serverId,
  sys,
  gpu,
  containers,
  services,
  runtimes,
  cpuHistory,
  onActionQueued,
}) {
  return (
    <div className="pad-tab-page">
      <div className="pad-card">
        <h3>
          {metricIcon("cpu")}
          <span>计算资源</span>
        </h3>
        <div className="stat-grid">
          <div>
            <div className="metric-title">CPU</div>
            <div className="metric-value">{server.cpu.toFixed(0)}%</div>
            <div className="metric-sub">{sys.cpus || "—"} 逻辑核</div>
          </div>
          <div>
            <div className="metric-title">内存</div>
            <div className="metric-value">{server.mem_pct.toFixed(0)}%</div>
            <div className="metric-sub">
              {formatBytes(server.mem_used)} / {formatBytes(server.mem_total)}
            </div>
          </div>
          <div>
            <div className="metric-title">负载</div>
            <div className="metric-value metric-value-sm">
              {server.load1?.toFixed(2)}
            </div>
            <div className="metric-sub">
              {server.load5?.toFixed(2)} / {server.load15?.toFixed(2)}
            </div>
          </div>
          <div>
            <div className="metric-title">进程</div>
            <div className="metric-value">{server.processes || "—"}</div>
          </div>
        </div>
      </div>
      <RuntimePanel
        serverId={serverId}
        runtimes={runtimes || []}
        online={server.online}
        onQueued={onActionQueued}
      />
      {gpu && (
        <div className="pad-card">
          <h3>GPU</h3>
          <div className="stat-grid">
            <div>
              <div className="metric-title">型号</div>
              <div className="metric-sub">{gpu.name}</div>
            </div>
            <div>
              <div className="metric-title">利用率</div>
              <div className="metric-value">{gpu.util_pct}%</div>
            </div>
            <div>
              <div className="metric-title">温度</div>
              <div className="metric-value">{gpu.temp}°C</div>
            </div>
            <div>
              <div className="metric-title">显存</div>
              <div className="metric-sub">
                {gpu.mem_used} / {gpu.mem_total}
              </div>
            </div>
          </div>
        </div>
      )}
      <div className="pad-card">
        <h3>CPU / 内存曲线</h3>
        <Chart option={cpuHistory} className="chart-box tall" />
      </div>
      <div className="pad-card">
        <h3>容器与服务</h3>
        <div className="svc-grid">
          {services.map((svc) => (
            <span className="svc" key={svc.name}>
              <span className={`dot ${svc.active ? "ok" : "critical"}`} />
              {svc.name}
            </span>
          ))}
          {containers.slice(0, 24).map((c) => (
            <span className="svc" key={c.name}>
              <span
                className={`dot ${
                  c.state === "running"
                    ? "ok"
                    : c.state === "exited"
                      ? "critical"
                      : "warning"
                }`}
              />
              {c.name}
            </span>
          ))}
          {!services.length && !containers.length && (
            <div className="empty-hint">无服务/容器明细</div>
          )}
        </div>
      </div>
    </div>
  );
}

function LogsTab({ logs, ingest, server }) {
  const staleAge = staleAgeOf(server);
  return (
    <div className="pad-tab-page">
      <div className="pad-card">
        <h3>
          最近告警 / 日志
          {ingest?._received_at
            ? ` · ${new Date(ingest._received_at * 1000).toLocaleString("zh-CN")}`
            : ""}
          {staleAge !== false && (
            <span className="badge stale" title="采集器已停止上报，这些是最后一次采集到的日志">
              {formatAge(staleAge)}
            </span>
          )}
        </h3>
        {logs.length ? (
          <div className="log-list">
            {logs.map((item, i) => (
              <div className="log-row" key={`${item.source}-${i}`}>
                <span className="log-src">{item.source || "log"}</span>
                <span className="log-line">{item.line}</span>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty-hint">
            暂无日志条目（Linux 需 journalctl/syslog；Windows 取系统警告/错误事件）
          </div>
        )}
      </div>
    </div>
  );
}

function SettingsTab({ server, sys, ingest, storage }) {
  // Read staleness off the server row, not off `storage`: a node can have a
  // dead collector and still show no pools at all (Windows, plain VPS), and
  // this row reports the ingest link itself, not the storage figures.
  const staleAge = staleAgeOf(server);
  const ingestState = !ingest ? (
    "未连接"
  ) : staleAge === false ? (
    "已连接"
  ) : (
    <span className="stale-value" title="采集器不再上报，深度数据停留在这个时间点">
      已断连 · {formatAge(staleAge)}
    </span>
  );
  const rows = [
    ["显示名", server.name],
    ["哪吒 Key", server.key],
    ["主机名", sys.hostname || "—"],
    ["系统", server.platform ? `${server.platform} ${server.platform_version || ""}` : sys.os || "—"],
    ["内核", sys.kernel || "—"],
    ["架构", server.arch || "—"],
    ["CPU", server.cpu_model || "—"],
    ["虚拟化", server.virtualization || "物理机"],
    ["IP", (sys.ips || []).join(", ") || "—"],
    ["存储池数", String(storage.pools.length || 0)],
    ["物理盘数", String(ingest?.disks?.length || 0)],
    ["深度采集", ingestState],
    [
      "采集时间",
      ingest?._received_at ? (
        <span className={staleAge !== false ? "stale-value" : undefined}>
          {new Date(ingest._received_at * 1000).toLocaleString("zh-CN")}
        </span>
      ) : (
        "—"
      ),
    ],
  ];
  return (
    <div className="pad-tab-page">
      <div className="pad-card">
        <h3>节点信息</h3>
        <div className="stat-list">
          {rows.map(([k, v]) => (
            <div className="stat-row" key={k}>
              <span className="k">{k}</span>
              <span className="v">{v}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function ActionPanel({
  server,
  serverId,
  capabilities,
  pendingActions,
  recentActions,
  onQueued,
}) {
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState("");

  const run = async (action, label) => {
    if (!server.online) {
      setMsg("节点离线，无法下发");
      return;
    }
    const ok = window.confirm(
      `确认对「${server.name}」执行：${label}？\n\n动作将在下一次采集（约 1 分钟内）由节点执行。`,
    );
    if (!ok) return;
    setBusy(action);
    setMsg("");
    try {
      await enqueueAction(serverId, action);
      setMsg(`${label} 已排队`);
      onQueued?.();
    } catch (err) {
      setMsg(String(err.message || err));
    } finally {
      setBusy(null);
    }
  };

  const last = recentActions?.[0];
  const canUpdate = capabilities.system_update !== false;

  return (
    <div className="action-panel">
      <div className="action-title">运维操作</div>
      <div className="action-btns">
        <button
          type="button"
          className="action-btn reboot"
          disabled={!!busy || !server.online}
          onClick={() => run("reboot", "重启")}
        >
          {busy === "reboot" ? "排队中…" : "Reboot"}
        </button>
        <button
          type="button"
          className="action-btn update"
          disabled={!!busy || !server.online || !canUpdate}
          onClick={() => run("system_update", "一键更新系统")}
          title={canUpdate ? "apt/winget 系统更新" : "此节点不支持系统更新"}
        >
          {busy === "system_update" ? "排队中…" : "一键更新系统"}
        </button>
      </div>
      {pendingActions > 0 && (
        <div className="action-hint warn">待执行 {pendingActions} 个动作</div>
      )}
      {msg && <div className="action-hint">{msg}</div>}
      {last && (
        <div className="action-hint muted">
          最近：{last.action}
          {last.target ? `/${last.target}` : ""} · {last.status}
        </div>
      )}
    </div>
  );
}

function RuntimePanel({ serverId, runtimes, online, onQueued, compact }) {
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState("");

  const updateOne = async (runtime) => {
    if (!online) return;
    const ok = window.confirm(
      `确认更新开发环境「${runtime.name}」？（当前 ${runtime.version}）\n将在约 1 分钟内由节点执行。`,
    );
    if (!ok) return;
    setBusy(runtime.id);
    setMsg("");
    try {
      await enqueueAction(serverId, "runtime_update", runtime.id);
      setMsg(`${runtime.name} 更新已排队`);
      onQueued?.();
    } catch (err) {
      setMsg(String(err.message || err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className={`pad-card runtime-panel ${compact ? "compact" : ""}`}>
      <h3>
        {metricIcon("cpu")}
        <span>开发环境 · {runtimes.length}</span>
      </h3>
      {runtimes.length ? (
        <div className="runtime-list">
          {runtimes.map((rt) => (
            <div className="runtime-row" key={rt.id}>
              <div className="runtime-meta">
                <strong>{rt.name}</strong>
                <span>v{rt.version}</span>
              </div>
              <button
                type="button"
                className="runtime-update"
                disabled={!!busy || !online}
                onClick={() => updateOne(rt)}
              >
                {busy === rt.id ? "…" : "更新"}
              </button>
            </div>
          ))}
        </div>
      ) : (
        <div className="empty-hint">
          等待采集器上报（安装新工具后约 1 分钟自动出现）
        </div>
      )}
      {msg && <div className="action-hint">{msg}</div>}
    </div>
  );
}

function prettyService(name) {
  const map = {
    "nezha-agent": "哪吒探针",
    tailscaled: "Tailscale",
    Tailscale: "Tailscale",
    docker: "Docker",
    nginx: "Nginx",
    redis: "Redis",
    ssh: "SSH",
    sshd: "SSH",
    "ssh-agent": "SSH Agent",
    Spooler: "打印服务",
    "Docker Desktop Service": "Docker Desktop",
    "com.docker.service": "Docker Desktop",
  };
  return map[name] || name.replace(/\.service$/i, "");
}

function MetricCard({ kind, title, value, sub, spark, valueClass }) {
  return (
    <article className="metric-card">
      <div className={`metric-icon ${kind}`}>{metricIcon(kind)}</div>
      <div className="metric-body">
        <div className="metric-title">{title}</div>
        <div className={`metric-value ${valueClass || ""}`}>{value}</div>
        <div className="metric-sub">{sub}</div>
      </div>
      <Chart option={spark} className="spark" />
    </article>
  );
}

function CheckRow({ label, ok }) {
  return (
    <div className="check-row">
      <span className={`check-icon ${ok ? "ok" : "bad"}`}>
        {ok ? <IconCheck /> : "!"}
      </span>
      <span className="check-label">{label}</span>
      <span className={`check-status ${ok ? "ok" : "bad"}`}>
        {ok ? "正常" : "异常"}
      </span>
    </div>
  );
}

function DiskBay({ disks }) {
  if (!disks.length) {
    return <div className="empty-hint">暂无硬盘明细</div>;
  }
  return (
    <div className="disk-bay">
      <div className="disk-list">
        {disks.map((disk, i) => {
          const slot = disk.device?.replace("/dev/", "") || `Disk${i + 1}`;
          const hot =
            disk.health && String(disk.health).toLowerCase() !== "healthy";
          return (
            <div className="disk-row" key={disk.device || i}>
              <span className="disk-slot" title={disk.device}>
                <IconHdd />
                <em>{slot}</em>
              </span>
              <span className="disk-size" title={disk.model || ""}>
                {disk.model ? `${disk.model} · ` : ""}
                {disk.size || "—"}
              </span>
              <span className={`disk-temp ${hot ? "hot" : ""}`}>
                {disk.temp != null ? `${disk.temp}°C` : "—"}
              </span>
            </div>
          );
        })}
      </div>
      <div className="disk-lights" aria-hidden="true">
        {disks.map((disk, i) => (
          <span
            key={disk.device || i}
            className={`disk-light ${
              disk.health && String(disk.health).toLowerCase() !== "healthy"
                ? "hot"
                : "ok"
            }`}
            title={disk.device}
          />
        ))}
      </div>
    </div>
  );
}
