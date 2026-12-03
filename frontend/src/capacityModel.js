// Pure derivations for the capacity page (DESIGN §3.7). Dependency-free so
// capacityModel.test.mjs runs under plain `node --test`.

export const MEM_RESERVE_BYTES = 2 ** 30;
export const CERT_CRIT_DAYS = 14;
export const CERT_WARN_DAYS = 30;
export const COMMON_PORTS = new Set([22, 80, 443]);

const DASH = "—";
const DEC_UNITS = ["B", "KB", "MB", "GB", "TB"];

/** Decimal bytes for disk / traffic / databases: "412 GB", "14.6 GB". */
export function fmtBytes(b) {
  if (b == null || !Number.isFinite(Number(b))) return DASH;
  let v = Number(b);
  let i = 0;
  while (v >= 1000 && i < DEC_UNITS.length - 1) {
    v /= 1000;
    i += 1;
  }
  const text = v >= 100 ? String(Math.round(v)) : String(Number(v.toFixed(1)));
  return `${text} ${DEC_UNITS[i]}`;
}

/** Project memory: binary math labelled MB/GB, as in the mockup. */
export function fmtMem(b) {
  if (!b) return DASH;
  const mib = b / 2 ** 20;
  return mib >= 1024 ? `${(mib / 1024).toFixed(2)} GB` : `${Math.round(mib)} MB`;
}

export function median(values) {
  const a = values.filter((x) => Number.isFinite(x)).sort((x, y) => x - y);
  if (!a.length) return null;
  const mid = Math.floor(a.length / 2);
  return a.length % 2 ? a[mid] : (a[mid - 1] + a[mid]) / 2;
}


const num = (x) => (typeof x === "number" && Number.isFinite(x) ? x : null);
const round1 = (x) => Math.round(x * 10) / 10;
const gib1 = (b) => (b / 2 ** 30).toFixed(1);
/** Ratio / small-number display: one decimal below 10, integer above. */
const ratio = (x) => (x < 10 ? String(round1(x)) : String(Math.round(x)));

/** Memory: page cache is reclaimable and never counted as used (B4). */
export function memBar(host) {
  const total = num(host?.mem_total);
  const avail = num(host?.mem_available);
  if (!total || avail == null) return null;
  const free = num(host?.mem_free);
  const app = Math.max(total - avail, 0);
  const cache = free == null ? 0 : Math.max(avail - free, 0);
  const reserve = MEM_RESERVE_BYTES;
  const room = Math.max(total - app - reserve, 0);
  const pct = {
    app: (app / total) * 100,
    cache: (Math.min(cache, room) / total) * 100,
    reserve: (reserve / total) * 100,
  };
  return { total, app, cache, reserve, room, pct };
}

/** CPU in cores from the live percentage; peak from the 24 h metrics max. */
function cpuRoom(host, live, peaks) {
  const cpus = num(host?.cpus);
  const pct = num(live?.cpu);
  const used = cpus != null && pct != null ? round1((pct / 100) * cpus) : null;
  const room = used != null ? round1(Math.max(cpus - used, 0)) : null;
  const peakPct = num(peaks?.cpu);
  const peak = cpus != null && peakPct != null ? round1((peakPct / 100) * cpus) : null;
  return { cpus, used, room, peak, pct: cpus && used != null ? (used / cpus) * 100 : 0 };
}

function diskRoom(host, projectsBytes) {
  const total = num(host?.disk_total);
  const used = num(host?.disk_used);
  const free = num(host?.disk_free);
  const pct = total && used != null ? (used / total) * 100 : null;
  const projects = num(projectsBytes);
  const system = used != null && projects != null ? Math.max(used - projects, 0) : null;
  return { total, used, free, pct, projects, system };
}

const ESTIMATE_KINDS = new Set(["compose", "container", "pm2"]);
const DIM_LABEL = { mem: "内存", cpu: "CPU", disk: "磁盘" };

/** "Room for N more projects like the current median one" (an estimate). */
function estimate(projects, room) {
  const sample = projects.filter(
    (p) => ESTIMATE_KINDS.has(p?.kind) && num(p?.running) > 0 && num(p?.mem_bytes) > 0,
  );
  const medians = {
    mem: median(sample.map((p) => num(p.mem_bytes))),
    cpu: median(sample.map((p) => num(p.cpu))),
    disk: median(sample.map((p) => num(p.disk_bytes))),
  };
  const dims = {};
  for (const k of ["mem", "cpu", "disk"]) {
    if (medians[k] > 0 && room[k] != null) dims[k] = room[k] / medians[k];
  }
  const keys = Object.keys(dims);
  if (!sample.length || !keys.length) return { n: null, tight: null, medians, dims, sample: sample.length };
  const tight = keys.reduce((a, b) => (dims[b] < dims[a] ? b : a));
  return { n: Math.floor(dims[tight]), tight, medians, dims, sample: sample.length };
}

// ---- projects ----
const domainsOf = (p) => (Array.isArray(p?.domains) ? p.domains : []);
const httpOf = (d) => num(d?.http);

export function projectStatus(p) {
  const running = num(p?.running) ?? 0;
  const expected = num(p?.expected) ?? 0;
  const domains = domainsOf(p);
  if (expected > 0 && running === 0) return "off";
  if (num(p?.unhealthy) > 0 || domains.some((d) => d?.error || httpOf(d) >= 500)) return "crit";
  if (domains.some((d) => num(d?.cert_days) != null && d.cert_days <= CERT_CRIT_DAYS)) return "warn";
  if (running > 0 && running < expected) return "warn";
  return "ok";
}

const STATUS_LABEL = { ok: "健康", warn: "需留意", crit: "异常", off: "已停" };
const SEV = { crit: 0, warn: 1, off: 2, ok: 3 };
const STATE_LABEL = { exited: "已退出", dead: "已退出", created: "未启动", restarting: "重启中", paused: "已暂停" };

export function probeFailText(error) {
  if (error === "timeout") return "探测失败：连接超时";
  if (error === "refused") return "探测失败：连接被拒绝";
  if (String(error).startsWith("tls:")) return "探测失败：证书校验失败";
  if (error === "bad response") return "探测失败：响应异常";
  return "探测失败：连接失败";
}

/** Worst domain wins: probe failure > 5xx > 4xx > rest. */
function httpCell(domains) {
  const failed = domains.find((d) => d?.error);
  if (failed) return { text: probeFailText(failed.error), cls: "crit" };
  const codes = domains.map(httpOf).filter((c) => c != null);
  if (!codes.length) return null;
  const worst = Math.max(...codes);
  return { text: String(worst), cls: worst < 400 ? "ok" : worst < 500 ? "warn" : "crit" };
}

function runText(p, status) {
  const kind = p?.kind;
  if (kind === "pm2") return `PM2 ${p?.pm2_status ?? DASH}`;
  if (kind === "static") return p?.note === "php" ? "PHP 站" : "静态站";
  if (kind === "external") return "外部后端";
  if (kind === "process") return "进程";
  return `${num(p?.running) ?? 0}/${num(p?.expected) ?? 0}${status === "off" ? " 已停" : ""}`;
}

function workloadText(w) {
  if (w?.type === "pm2") return `PM2 · ${w?.name ?? DASH}`;
  const state = w?.state && w.state !== "running" ? `（${STATE_LABEL[w.state] ?? w.state}）` : "";
  return `${w?.name ?? DASH}${state}`;
}

function partsOf(p) {
  let c = (Array.isArray(p?.workloads) ? p.workloads : []).map(workloadText);
  if (p?.kind === "static") c = ["（nginx 直出目录）"];
  if (p?.kind === "external") c = ["（外部后端）"];
  const dbs = Array.isArray(p?.dbs) ? p.dbs : [];
  return {
    c,
    p: Array.isArray(p?.ports) ? p.ports.map(String) : [],
    db: dbs.map((d) => `${d?.engine ?? DASH} · ${d?.name ?? DASH} ${fmtBytes(num(d?.bytes))}`),
  };
}

export function projectRow(p) {
  const status = projectStatus(p);
  const domains = domainsOf(p);
  const msList = domains.map((d) => num(d?.ms)).filter((x) => x != null);
  const certList = domains.map((d) => num(d?.cert_days)).filter((x) => x != null);
  const cert = certList.length ? Math.min(...certList) : null;
  const dbSizes = (Array.isArray(p?.dbs) ? p.dbs : []).map((d) => num(d?.bytes)).filter((x) => x != null);
  const mem = num(p?.mem_bytes);
  return {
    name: String(p?.name ?? DASH),
    status,
    statusLabel: STATUS_LABEL[status],
    cls: status === "crit" ? "row-crit" : status === "warn" ? "row-warn" : "",
    domains: domains.map((d) => String(d?.name ?? DASH)),
    run: runText(p, status),
    restarts: num(p?.restarts) ?? 0,
    http: httpCell(domains),
    ms: msList.length ? Math.max(...msList) : null,
    cert,
    certCls: cert == null ? "" : cert <= CERT_CRIT_DAYS ? "crit" : cert <= CERT_WARN_DAYS ? "warn" : "",
    cpu: num(p?.cpu),
    mem,
    memText: fmtMem(mem),
    disk: num(p?.disk_bytes),
    db: dbSizes.length ? dbSizes.reduce((a, b) => a + b, 0) : null,
    parts: partsOf(p),
  };
}

/** Default order: crit, warn, off, ok; bigger memory first inside a tier. */
function defaultProjectOrder(a, b) {
  return SEV[a.status] - SEV[b.status] || (b.mem ?? 0) - (a.mem ?? 0);
}

const SORT_VALUE = {
  ms: (r) => r.ms ?? 1e12,
  cert: (r) => r.cert ?? -1,
  cpu: (r) => r.cpu ?? -1,
  mem: (r) => r.mem ?? -1,
  disk: (r) => r.disk ?? -1,
  db: (r) => r.db ?? -1,
};

/** key null = default order; dir -1 descending, 1 ascending. */
export function sortProjects(rows, key, dir) {
  const val = SORT_VALUE[key];
  return [...rows].sort(val ? (a, b) => (val(a) - val(b)) * dir : defaultProjectOrder);
}

const PROJECT_FILTERS = {
  all: () => true,
  bad: (r) => r.status !== "ok",
  cert: (r) => r.cert != null && r.cert <= CERT_CRIT_DAYS,
};

export function filterProjects(rows, filter) {
  return rows.filter(PROJECT_FILTERS[filter] ?? PROJECT_FILTERS.all);
}

const countBy = (filters, rows) =>
  Object.fromEntries(Object.entries(filters).map(([k, f]) => [k, rows.filter(f).length]));

// ---- ports ----
// ponytail: one hard-coded process rule (Kuo, Amendment A5); keyed on the owner process, not the port.
// Upgrade path: an env allow-list of intended public ports if more such cases appear.
const isExpectedByProcess = (r) => r?.proto === "udp" && r?.owner_type === "process" && r?.owner === "tailscaled";

/** Publicly reachable by design: 22/80/443, or the tailscaled UDP listener. */
export function expectedOpen(r) {
  return COMMON_PORTS.has(num(r?.port)) || isExpectedByProcess(r);
}

export function portRowClass(r) {
  const eff = r?.v4 === "na" ? r?.v6 : r?.v4;
  if ((r?.v4 === "open" || r?.v6 === "open") && !expectedOpen(r)) return "row-crit";
  if ((r?.scope === "any" || r?.scope === "addr") && (eff === "blocked" || eff === "unknown")) return "row-warn";
  return "";
}

const SCOPE_LABEL = { any: "全部网卡", addr: "指定地址", ts: "Tailscale", lo: "本机" };
const PORT_SEV = { "row-crit": 0, "row-warn": 1, "": 2 };

function reachCell(v, common) {
  if (v === "open") return { text: "放行", cls: common ? "tag ok" : "tag crit" };
  if (v === "blocked") return { text: "挡住", cls: "tag ok" };
  if (v === "unknown") return { text: "未核实", cls: "tag off" };
  return { text: DASH, cls: "muted" };
}

function ownerText(r) {
  if (r?.owner_type === "container") return `容器 ${r?.owner ?? DASH}`;
  if (r?.owner_type === "pm2") return `PM2 ${r?.owner ?? DASH}`;
  return String(r?.owner ?? DASH);
}

function portProject(r) {
  if (r?.project) return String(r.project);
  if (r?.tag === "shared") return "（共享）";
  if (r?.tag === "orphan") return "（孤儿）";
  if (r?.owner === "nginx") return "（全部网站）";
  return DASH;
}

function portRow(r) {
  const cls = portRowClass(r);
  const common = expectedOpen(r);
  const wide = r?.scope === "any" || r?.scope === "addr";
  return {
    port: num(r?.port),
    proto: String(r?.proto ?? DASH),
    scope: r?.scope,
    scopeLabel: SCOPE_LABEL[r?.scope] ?? DASH,
    scopeCls: wide && cls ? "tag warn" : "tag",
    v4: reachCell(r?.v4, common),
    v6: reachCell(r?.v6, common),
    owner: ownerText(r),
    project: portProject(r),
    open: r?.v4 === "open" || r?.v6 === "open",
    expectedTag: isExpectedByProcess(r),
    cls,
  };
}

/** Red, then yellow, then the rest; port ascending inside a tier. */
function sortPorts(rows) {
  return [...rows].sort((a, b) => PORT_SEV[a.cls] - PORT_SEV[b.cls] || (a.port ?? 0) - (b.port ?? 0));
}

const PORT_FILTERS = {
  all: () => true,
  any: (r) => r.scope === "any",
  public: (r) => r.open,
  flag: (r) => r.cls !== "",
};

export function filterPorts(rows, filter) {
  return rows.filter(PORT_FILTERS[filter] ?? PORT_FILTERS.all);
}

// ---- 58XX ledger ----
const BLOCK_FIRST = 5800;
const BLOCK_COUNT = 10;
const BLOCK_SIZE = 10;

const joinUnique = (list) => [...new Set(list)].join(" · ");

export function ledger(ports, reservations) {
  const rows = Array.isArray(ports) ? ports : [];
  const entries = Array.isArray(reservations?.entries) ? reservations.entries : [];
  const counts = { used: 0, reserved: 0, free: 0 };
  const blocks = Array.from({ length: BLOCK_COUNT }, (_, b) => {
    const start = BLOCK_FIRST + b * BLOCK_SIZE;
    const end = start + BLOCK_SIZE - 1;
    const inBlock = rows.filter((r) => num(r?.port) >= start && num(r?.port) <= end);
    const lit = new Set(inBlock.map((r) => r.port - start));
    const resv = entries.filter((e) => num(e?.start) <= end && num(e?.end) >= start);
    const state = lit.size ? "used" : resv.length ? "reserved" : "free";
    counts[state] += 1;
    const cells = Array.from({ length: BLOCK_SIZE }, (_, i) => {
      if (lit.has(i)) return "u";
      const port = start + i;
      return state === "reserved" && resv.some((e) => e.start <= port && e.end >= port) ? "r" : "";
    });
    let who = "空闲";
    if (state === "used") who = joinUnique(inBlock.map((r) => String(r?.project || r?.owner || DASH)));
    if (state === "reserved") who = joinUnique(resv.map((e) => `${e?.name ?? DASH}（预留）`));
    return { start, range: `${start}–${String(end).slice(2)}`, state, cells, who, usedCount: lit.size };
  });
  const resvConfigured = reservations != null;
  const tag = resvConfigured
    ? `占用 ${counts.used} · 预留 ${counts.reserved} · 空闲 ${counts.free}`
    : `占用 ${counts.used} · 空闲 ${counts.free}`;
  return { blocks, ...counts, tag, resvConfigured, skipped: num(reservations?.skipped) ?? 0 };
}

// ---- traffic ----
const HOUR_MS = 3600 * 1000;
/** Fewer hours of data than this: no month-end projection (an early-month guess is noise). */
export const PROJECTION_MIN_HOURS = 72;
export const PROJECTION_PENDING_TEXT = `统计不足 ${PROJECTION_MIN_HOURS / 24} 天，暂不预测`;

/** P1: percentage and projection use the quota basis (outbound by default). */
export function trafficView(traffic, plan, nowMs) {
  const basis = plan?.quota_basis === "both" ? "both" : "out";
  const quota = num(plan?.quota_bytes);
  const empty = { used: null, rx: null, tx: null, today: null, basisBytes: null, pct: null, projected: null };
  if (!traffic) return { basis, quota, ...empty, sinceLabel: null };
  const rx = num(traffic.month_rx) ?? 0;
  const tx = num(traffic.month_tx) ?? 0;
  const basisBytes = basis === "both" ? rx + tx : tx;
  const since = typeof traffic.since === "string" ? traffic.since : null;
  const sinceMs = since ? Date.parse(`${since}T00:00:00Z`) : NaN;
  const now = new Date(nowMs);
  const monthEnd = Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1);
  const elapsed = Math.max(nowMs - sinceMs, HOUR_MS);
  const enoughData = nowMs - sinceMs >= PROJECTION_MIN_HOURS * HOUR_MS;
  const remaining = Math.max(monthEnd - nowMs, 0);
  return {
    basis,
    quota,
    used: rx + tx,
    rx,
    tx,
    today: (num(traffic.today_rx) ?? 0) + (num(traffic.today_tx) ?? 0),
    basisBytes,
    pct: quota ? (basisBytes * 100) / quota : null,
    projected: enoughData ? basisBytes + (basisBytes * remaining) / elapsed : null,
    sinceLabel: since ? `自 ${since.slice(5)} 起统计` : null,
  };
}

// ---- freshness ----
const FRESH_TIERS = { base: [180, 600], probe: [900, 3600], sizes: [7200, 21600] };

function freshness(ts, tier, nowMs) {
  if (num(ts) == null) return { cls: "off", age: null };
  const age = Math.max(nowMs / 1000 - ts, 0);
  const [ok, warn] = FRESH_TIERS[tier];
  return { cls: age <= ok ? "ok" : age <= warn ? "warn" : "crit", age };
}

// ---- page view ----
const list = (x) => (Array.isArray(x) ? x : []);
const splitBytes = (b) => {
  const [n, unit = ""] = fmtBytes(b).split(" ");
  return { n, unit };
};
const pctText = (x) => (x == null ? DASH : String(Number(x.toFixed(1))));
/** Bytes per second to Mbps text. */
const mbps = (bps) => (num(bps) == null ? DASH : ratio((bps * 8) / 1e6));
const BASIS_LABEL = { out: "出站", both: "进 + 出" };
const SECONDS_PER_DAY = 86400;

function cpuView(cpu, host) {
  const load = list(host.load).map((x) => (num(x) == null ? DASH : x.toFixed(2)));
  const peak = cpu.peak != null ? `，峰值 ${cpu.peak} 核` : "";
  return {
    ...cpu,
    title: `CPU（${cpu.cpus ?? DASH} vCPU）`,
    free: cpu.room != null ? String(cpu.room) : DASH,
    load: load.length ? load.join(" / ") : DASH,
    aria: `CPU 已用 ${cpu.used ?? DASH} 核${peak}`,
  };
}

function memView(mem) {
  if (!mem) return { title: `内存（${DASH}）`, free: DASH, pct: { app: 0, cache: 0, reserve: 0 }, app: DASH, cache: DASH, reserve: DASH, aria: "内存 未知" };
  const [app, cache, reserve] = [mem.app, mem.cache, mem.reserve].map(gib1);
  return {
    ...mem,
    title: `内存（${gib1(mem.total)} GiB）`,
    free: gib1(mem.room),
    app,
    cache,
    reserve,
    totalText: gib1(mem.total),
    aria: `内存 应用实占 ${app}，页缓存 ${cache}，安全保留 ${reserve}`,
  };
}

function diskView(disk) {
  const used = fmtBytes(disk.used);
  const pct = disk.pct == null ? DASH : `${Math.round(disk.pct)}%`;
  return {
    ...disk,
    title: `磁盘（${fmtBytes(disk.total)}）`,
    free: splitBytes(disk.free),
    freeText: fmtBytes(disk.free),
    usedText: `已用 ${used} · ${pct}`,
    splitText: `项目占 ${fmtBytes(disk.projects)} · 系统/镜像 ${fmtBytes(disk.system)}`,
    aria: `磁盘已用 ${used}，${pct}`,
  };
}

function estimateView(est, mem, cpu, disk) {
  const n = (k) => (est.dims[k] == null ? DASH : ratio(est.dims[k]));
  const med = est.medians;
  return {
    ...est,
    tightLabel: est.tight ? DIM_LABEL[est.tight] : null,
    memLine: {
      total: mem.totalText ?? DASH,
      app: mem.app,
      reserve: mem.reserve,
      room: mem.room != null ? `${gib1(mem.room)} GiB` : DASH,
      median: med.mem != null ? `${(med.mem / 2 ** 30).toFixed(2)} GiB` : DASH,
      n: n("mem"),
    },
    cpuLine: { room: cpu.free, median: med.cpu != null ? med.cpu.toFixed(2) : DASH, n: n("cpu") },
    diskLine: { room: disk.freeText, median: fmtBytes(med.disk), n: n("disk") },
    note: est.sample
      ? `中位数取自当前 ${est.sample} 个在跑的项目；新项目若明显更大，按比例折算。`
      : "暂无在跑的项目，无法估算。",
  };
}

function trafficPanel(t, live, peaks, plan) {
  const { net_in: rateIn, net_out: rateOut } = live ?? {};
  const { net_in: peakIn, net_out: peakOut } = peaks ?? {};
  const peakList = [num(peakIn), num(peakOut)].filter((x) => x != null);
  const bps = num(plan?.bandwidth_bps);
  const basisLabel = BASIS_LABEL[t.basis];
  const pct = pctText(t.pct);
  const quota = fmtBytes(t.quota);
  return {
    ...t,
    basisLabel,
    pctText: pct,
    barPct: t.pct == null ? 0 : Math.min(t.pct, 100),
    usedText: t.used == null ? DASH : fmtBytes(t.used),
    ofText: t.used == null ? "等待首次计数" : `本月已用（进 + 出）· 出 ${fmtBytes(t.tx)} / 进 ${fmtBytes(t.rx)}`,
    tagText: t.sinceLabel ?? "等待首次计数",
    projectedText: fmtBytes(t.projected),
    aria: `已用 ${fmtBytes(t.basisBytes)}（${basisLabel}），额度 ${quota}，${pct}%`,
    verdictS: t.quota ? `额度 ${quota} · 已用 ${pct}%（${basisLabel}）` : "未配置额度",
    rateOut: mbps(rateOut),
    rateIn: mbps(rateIn),
    peak: peakList.length ? mbps(Math.max(...peakList)) : DASH,
    bandwidth: bps == null ? null : bps >= 1e9 ? { n: String(Number((bps / 1e9).toFixed(1))), unit: "Gbps" } : { n: String(Math.round(bps / 1e6)), unit: "Mbps" },
    today: t.today == null ? { n: DASH, unit: "" } : splitBytes(t.today),
  };
}

function orphanWorkload(w, nowMs) {
  const mem = fmtMem(num(w?.mem_bytes));
  const name = `${w?.name ?? DASH}${w?.type === "pm2" ? "（PM2）" : ""}`;
  if (w?.type === "compose") return { name, text: `${num(w?.running) ?? 0}/${num(w?.expected) ?? 0} 在跑 · ${mem}`, isNum: true };
  if (w?.type === "pm2") return { name, text: `${w?.state ?? DASH} · ${mem}`, isNum: true };
  if (w?.state !== "running") return { name, text: STATE_LABEL[w?.state] ?? String(w?.state ?? DASH), isNum: false };
  const started = num(w?.started_at);
  const days = started == null ? null : Math.floor(Math.max(nowMs / 1000 - started, 0) / SECONDS_PER_DAY);
  return { name, text: days == null ? `运行中 · ${mem}` : `运行 ${days} 天 · ${mem}`, isNum: true };
}

const ORPHAN_REASON = { no_backend: "无反代、无目录", extra: "额外探测目标" };

function orphanDomain(d) {
  let text = ORPHAN_REASON[d?.reason] ?? `反代 → ${d?.target ?? DASH} 无人监听`;
  if (d?.error) text += ` · ${probeFailText(d.error)}`;
  return { name: String(d?.name ?? DASH), text };
}

function orphansView(o, nowMs) {
  const dbs = list(o?.dbs).map((d) => ({
    label: `未自动归属的库 · ${d?.engine ?? DASH} · ${d?.name ?? DASH}`,
    value: fmtBytes(num(d?.bytes)),
  }));
  const bak = num(o?.nginx_bak) ?? 0;
  return {
    workloads: list(o?.workloads).map((w) => orphanWorkload(w, nowMs)),
    domains: list(o?.domains).map(orphanDomain),
    bak,
    dbs,
    residueCount: bak + dbs.length,
  };
}

function addrView(host) {
  const v4 = list(host.ipv4);
  const v6 = list(host.ipv6);
  const ts = list(host.tailscale);
  const text = (xs) => (xs.length ? xs.join(", ") : DASH);
  return [
    { k: "公网 IPv4", v: text(v4), tag: `${v4.length} / ${v4.length} · 共享`, cls: v4.length ? "tag ok" : "tag" },
    { k: "公网 IPv6", v: text(v6), tag: `${v6.length} 段`, cls: "tag" },
    { k: "Tailscale", v: text(ts), tag: "内网", cls: "tag" },
  ];
}

function verdictView({ projects, orphans, shared, est, traffic, ports }) {
  const total = projects.length;
  const off = projects.filter((p) => p.status === "off").length;
  const ok = projects.filter((p) => p.status === "ok").length;
  const live = projects.filter((p) => p.status !== "off");
  const failed = live.filter((p) => p.http?.text.startsWith("探测失败")).length;
  const fivexx = live.filter((p) => p.http && Number(p.http.text) >= 500).length;
  const certs = projects.filter((p) => p.cert != null && p.cert <= CERT_CRIT_DAYS).length;
  const health = [failed && `${failed} 探测失败`, fivexx && `${fivexx} 个 5xx`, certs && `${certs} 证书 ≤14 天`].filter(Boolean);
  const sharedUp = shared.filter((s) => s?.state === "running").length;
  const sharedText = shared.length ? ` · 共享容器 ${sharedUp}/${shared.length}` : "";
  const orphanN = orphans.workloads.length + orphans.domains.length;
  const crit = ports.filter((p) => p.cls === "row-crit").length;
  const used = splitBytes(traffic.used);
  return [
    { k: "上了什么项目", v: `${total} `, small: "个项目", s: orphanN ? `另有 ${orphanN} 个孤儿待认领` : "没有孤儿待认领", cls: "" },
    { k: "在不在跑", v: String(total - off), small: `/${total} 在跑`, s: (off ? `${off} 个全部容器已停` : "全部在跑") + sharedText, cls: "" },
    {
      k: "健不健康",
      v: String(ok),
      small: `/${total} 健康`,
      s: health.length ? health.join(" · ") : ok === total ? "全部健康" : "有项目需留意",
      cls: ok < total ? "is-warn" : "",
    },
    est.n == null
      ? { k: "还剩多少位置", v: `${DASH} `, small: "个同量级项目", s: "暂无在跑的项目，无法估算", cls: "" }
      : { k: "还剩多少位置", v: `≈ ${est.n} `, small: "个同量级项目", s: `卡在${DIM_LABEL[est.tight]} · 估算`, cls: "" },
    { k: "本月流量", v: `${used.n} `, small: used.unit, s: traffic.verdictS, cls: "" },
    { k: "端口", v: `${ports.length} `, small: "个监听", s: crit ? `${crit} 个非常规端口公网可达` : "没有非常规端口公网可达", cls: crit ? "is-crit" : "" },
  ];
}

/** Everything the capacity page renders; tolerates any missing key. */
export function deriveView(resp, live, nowMs) {
  const doc = resp?.capacity ?? {};
  const host = doc.host ?? {};
  const projectsRaw = list(doc.projects);
  const cpu = cpuView(cpuRoom(host, live, resp?.peaks), host);
  const mem = memView(memBar(host));
  const disk = diskView(diskRoom(host, doc.disk_projects_bytes));
  const room = { cpu: cpu.room, mem: mem.room ?? null, disk: num(host.disk_free) };
  const est = estimateView(estimate(projectsRaw, room), mem, cpu, disk);
  const projects = sortProjects(projectsRaw.map(projectRow), null, 1);
  const ports = sortPorts(list(doc.ports).map(portRow));
  const traffic = trafficPanel(trafficView(resp?.traffic ?? null, doc.plan, nowMs), live, resp?.peaks, doc.plan);
  const orphans = orphansView(doc.orphans, nowMs);
  const shared = list(doc.shared);
  const memGb = num(host.mem_total) == null ? DASH : Math.round(host.mem_total / 2 ** 30);
  const diskGb = num(host.disk_total) == null ? DASH : Math.round(host.disk_total / 1e9);
  return {
    subtitle: `${live?.name ?? DASH} · ${host.cpus ?? DASH} vCPU / ${memGb} GB / ${diskGb} GB`,
    fresh: [
      { label: "基础数据", ...freshness(doc.collected_at, "base", nowMs) },
      { label: "域名探测", ...freshness(doc.probe_at, "probe", nowMs) },
      { label: "目录/库大小", ...freshness(doc.sizes_at, "sizes", nowMs) },
    ],
    verdict: verdictView({ projects, orphans, shared, est, traffic, ports }),
    room,
    cpu,
    mem,
    disk,
    estimate: est,
    traffic,
    projects,
    projectCounts: countBy(PROJECT_FILTERS, projects),
    maxMem: Math.max(0, ...projects.map((p) => p.mem ?? 0)),
    orphans,
    addr: addrView(host),
    sites: num(doc.sites),
    ledger: ledger(doc.ports, doc.reservations ?? null),
    ports,
    portCounts: countBy(PORT_FILTERS, ports),
  };
}

const SPARK_W = 300;
const SPARK_H = 54;

/** Two polylines (in / out) for the 1 h sparkline, sharing one vertical max. */
export function sparkLines(points) {
  const rows = list(points);
  const ins = rows.map(({ net_in: v } = {}) => num(v) ?? 0);
  const outs = rows.map(({ net_out: v } = {}) => num(v) ?? 0);
  const max = Math.max(1, ...ins, ...outs);
  const step = rows.length > 1 ? SPARK_W / (rows.length - 1) : 0;
  const line = (vals) => vals.map((v, i) => `${round1(i * step)},${round1(SPARK_H - 4 - (v / max) * (SPARK_H - 12))}`).join(" ");
  return { in: line(ins), out: line(outs) };
}
