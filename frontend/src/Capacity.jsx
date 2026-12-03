import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import "./capacity.css";
import { fetchCapacity, fetchHistory, formatAge, useLiveServers } from "./api";
import { PROJECTION_PENDING_TEXT, deriveView, sparkLines } from "./capacityModel";
import { PortsPanel, ProjectsPanel } from "./CapacityTables";

const POLL_MS = 30000;
const TICK_MS = 5000;
const FRESH_WORD = { ok: "新鲜", warn: "偏旧", crit: "过期", off: "尚未采集" };

/** Capacity document now and every 30 s; a failed refresh keeps the last good data. */
function useCapacity(id) {
  const [state, setState] = useState({ data: undefined, error: null });
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await fetchCapacity(id);
        if (alive) setState((prev) => ({ data: data ?? prev.data ?? null, error: null }));
      } catch (err) {
        if (alive) setState((prev) => ({ ...prev, error: String(err?.message ?? err) }));
      }
    };
    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [id]);
  return state;
}

/** Last hour of metrics for the sparkline, refreshed every 30 s. */
function useHistory(id) {
  const [points, setPoints] = useState([]);
  useEffect(() => {
    let alive = true;
    const load = () =>
      fetchHistory(id, 1)
        .then((body) => alive && setPoints(Array.isArray(body?.points) ? body.points : []))
        .catch(() => {
          /* keep the last points */
        });
    load();
    const timer = setInterval(load, POLL_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [id]);
  return points;
}

function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return now;
}

function BackButton({ onClick }) {
  return (
    <button className="back-btn" type="button" aria-label="返回节点详情" onClick={onClick}>
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M15 18l-6-6 6-6" />
      </svg>
      返回详情
    </button>
  );
}

function Header({ view, onBack }) {
  return (
    <header className="head">
      <BackButton onClick={onBack} />
      <h1>
        容量大屏 <small>{view.subtitle}</small>
      </h1>
      <div className="spacer"></div>
      {view.fresh.map((f) => {
        const age = f.age == null ? "尚未采集" : formatAge(f.age);
        return (
          <span className="fresh" key={f.label}>
            <span className={`dot ${f.cls}`} role="img" aria-label={`${f.label}${FRESH_WORD[f.cls]}`}></span>
            {f.label} <span className="num">{age}</span>
          </span>
        );
      })}
    </header>
  );
}

function Verdict({ cells }) {
  return (
    <section className="verdict" aria-label="一眼结论">
      {cells.map((c) => (
        <div className={c.cls ? `vcell ${c.cls}` : "vcell"} key={c.k}>
          <span className="k">{c.k}</span>
          <span className="v num">
            {c.v}
            <small>{c.small}</small>
          </span>
          <span className="s">{c.s}</span>
        </div>
      ))}
    </section>
  );
}

const pctWidth = (x) => ({ width: `${Number(x ?? 0).toFixed(1)}%` });
const ACCENT = { background: "var(--accent)" };

function Ratio({ est, dim, n }) {
  const tight = est.tight === dim;
  return (
    <span className={tight ? "lim num" : "num"}>
      {n}
      {tight ? "（最紧）" : ""}
    </span>
  );
}

function Headroom({ view }) {
  const { cpu, mem, disk, estimate: est } = view;
  const { memLine: m, cpuLine: c, diskLine: d } = est;
  return (
    <section className="panel span-8" aria-labelledby="h-room">
      <div className="panel-head">
        <h2 id="h-room">资源余量</h2>
        <span className="q">各吃多少、还剩多少</span>
        <div className="right">
          <span className="tag">内存按应用实占计，页缓存不算已用</span>
        </div>
      </div>
      <div className="room">
        <div className="res">
          <div className="res-top">
            <span className="res-name">{cpu.title}</span>
            <span className="res-free num">
              {cpu.free} <small>核空闲</small>
            </span>
          </div>
          <div className="stack" role="img" aria-label={cpu.aria}>
            <span className="seg-used" style={pctWidth(cpu.pct)}></span>
          </div>
          <div className="legend">
            <span>
              <i style={ACCENT}></i>当前 {cpu.used ?? "—"} 核
            </span>
            <span>
              load <span className="num">{cpu.load}</span>
            </span>
            {cpu.peak != null && (
              <span>
                24h 峰值 <span className="num">{cpu.peak}</span>
              </span>
            )}
          </div>
        </div>
        <div className="res">
          <div className="res-top">
            <span className="res-name">{mem.title}</span>
            <span className="res-free num">
              {mem.free} <small>GiB 可放</small>
            </span>
          </div>
          <div className="stack" role="img" aria-label={mem.aria}>
            <span className="seg-used" style={pctWidth(mem.pct.app)}></span>
            <span className="seg-cache" style={pctWidth(mem.pct.cache)}></span>
            <span className="seg-reserve" style={pctWidth(mem.pct.reserve)}></span>
          </div>
          <div className="legend">
            <span>
              <i style={ACCENT}></i>应用实占 {mem.app}
            </span>
            <span>
              <i className="seg-cache"></i>页缓存 {mem.cache}（可回收）
            </span>
            <span>
              <i className="seg-reserve"></i>安全保留 {mem.reserve}
            </span>
          </div>
        </div>
        <div className="res">
          <div className="res-top">
            <span className="res-name">{disk.title}</span>
            <span className="res-free num">
              {disk.free.n} <small>{disk.free.unit} 空闲</small>
            </span>
          </div>
          <div className="stack" role="img" aria-label={disk.aria}>
            <span className="seg-used" style={pctWidth(disk.pct)}></span>
          </div>
          <div className="legend">
            <span>
              <i style={ACCENT}></i>
              {disk.usedText}
            </span>
            <span>{disk.splitText}</span>
          </div>
        </div>
      </div>
      <div className="estimate">
        <div className="est-big">
          <span className="n num">{est.n == null ? "—" : `≈ ${est.n}`}</span>
          <span className="u">
            个同量级项目
            <br />
            <span className="tag est">估算</span>
          </span>
        </div>
        <div className="formula">
          算法：<code>N = min(内存余量 ÷ 中位内存, CPU 余量 ÷ 中位 CPU, 磁盘余量 ÷ 中位磁盘)</code>
          <br />
          内存余量 = 总量 {m.total} − 应用实占 {m.app} − 安全保留 {m.reserve} = <b className="num">{m.room}</b>
          ；中位项目内存 <b className="num">{m.median}</b> → <Ratio est={est} dim="mem" n={m.n} />
          <br />
          CPU 余量 {c.room} 核 ÷ 中位 {c.median} 核 → <Ratio est={est} dim="cpu" n={c.n} />　磁盘余量 {d.room} ÷ 中位{" "}
          {d.median} → <Ratio est={est} dim="disk" n={d.n} />
          <br />
          {est.note}
        </div>
      </div>
    </section>
  );
}

function Traffic({ t, history }) {
  const spark = sparkLines(history);
  return (
    <section className="panel span-4" aria-labelledby="h-traffic">
      <div className="panel-head">
        <h2 id="h-traffic">流量与带宽</h2>
        <span className="q">自然月累计</span>
        <div className="right">
          <span className="tag">{t.tagText}</span>
        </div>
      </div>
      <div className="traffic-main">
        <div className="big-line">
          <span className="n num">{t.usedText}</span>
          <span className="of">{t.ofText}</span>
        </div>
        {t.quota == null ? (
          <div className="unconfigured">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <circle cx="12" cy="12" r="10" />
              <path d="M12 8v5M12 16h.01" />
            </svg>
            <span>
              <b style={{ color: "var(--text)" }}>未配置额度</b> —— 套餐月流量和带宽上限由所有者在生产 env 填写；填之前不显示百分比。
            </span>
          </div>
        ) : (
          <div>
            <div className="quota-bar" role="img" aria-label={t.aria}>
              <span style={pctWidth(t.barPct)}></span>
            </div>
            <div className="legend" style={{ marginTop: "6px" }}>
              <span>
                <span className="num">{t.pctText}%</span> 已用（按{t.basisLabel}）
              </span>
              {t.projected == null ? (
                <span>{PROJECTION_PENDING_TEXT}</span>
              ) : (
                <span>
                  按当前速度月底约 <span className="num">{t.projectedText}</span>
                </span>
              )}
            </div>
          </div>
        )}
        <svg className="spark" viewBox="0 0 300 54" preserveAspectRatio="none" role="img" aria-label="最近一小时进出速率">
          <polyline fill="none" stroke="#3da5f5" strokeWidth="1.6" points={spark.in} />
          <polyline fill="none" stroke="#35d07f" strokeWidth="1.6" opacity=".85" points={spark.out} />
        </svg>
        <div className="kv">
          <div>
            <div className="k">实时 出 / 进</div>
            <div className="v num">
              {t.rateOut} <small>/ {t.rateIn} Mbps</small>
            </div>
          </div>
          <div>
            <div className="k">24h 峰值</div>
            <div className="v num">
              {t.peak} <small>Mbps</small>
            </div>
          </div>
          <div>
            <div className="k">带宽上限</div>
            <div className="v">
              {t.bandwidth ? (
                <>
                  <span className="num">{t.bandwidth.n}</span> <small>{t.bandwidth.unit}</small>
                </>
              ) : (
                "未配置"
              )}
            </div>
          </div>
          <div>
            <div className="k">今日</div>
            <div className="v num">
              {t.today.n} <small>{t.today.unit}</small>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}

function Addresses({ rows, sites }) {
  return (
    <section className="panel span-4" aria-labelledby="h-ip">
      <div className="panel-head">
        <h2 id="h-ip">IP 地址</h2>
        <span className="q">用了多少</span>
      </div>
      <div className="addr">
        {rows.map((r) => (
          <div className="addr-row" key={r.k}>
            <span className="k">{r.k}</span>
            <span className="v num">{r.v}</span>
            <span className={r.cls}>{r.tag}</span>
          </div>
        ))}
      </div>
      <div className="ipnote">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M20 6L9 17l-5-5" />
        </svg>
        <span>
          <b>IP 不是瓶颈。</b>全部 <span className="num">{sites ?? "—"}</span> 个网站经 SNI 共用这一个 IPv4，再加站点不需要新 IP。
        </span>
      </div>
    </section>
  );
}

const RESV_STRIPE = { background: "repeating-linear-gradient(135deg,#3a4c70 0 3px,#22304c 3px 6px)" };

function Ledger({ l }) {
  const tag = l.skipped > 0 ? `${l.tag} · 预留表有 ${l.skipped} 行无法解析` : l.tag;
  return (
    <section className="panel span-8" aria-labelledby="h-blocks">
      <div className="panel-head">
        <h2 id="h-blocks">58XX 端口块账本</h2>
        <span className="q">每块 10 个端口，一个项目一块</span>
        <div className="right">
          <span className="tag">{tag}</span>
        </div>
      </div>
      <div className="blocks">
        {l.blocks.map((b) => (
          <div className={`block is-${b.state}`} key={b.start} role="img" aria-label={`${b.start}-${b.start + 9}：${b.who}`}>
            <span className="range">{b.range}</span>
            <div className="cells" aria-hidden="true">
              {b.cells.map((c, i) => (
                <i key={i} className={c || undefined}></i>
              ))}
            </div>
            <span className="who" title={b.who}>
              {b.who}
              {b.state === "used" && (
                <>
                  {" · "}
                  <span className="num">{b.usedCount}</span>/10
                </>
              )}
            </span>
          </div>
        ))}
      </div>
      <div className="block-legend">
        <span>
          <i style={ACCENT}></i>正在监听
        </span>
        {l.resvConfigured && (
          <span>
            <i style={RESV_STRIPE}></i>已预留未启用
          </span>
        )}
        <span>
          <i style={{ background: "#16223c" }}></i>空闲
        </span>
      </div>
      {!l.resvConfigured && (
        <div className="resv-missing">
          <span className="dot off"></span>预留表未配置 —— 只按实时监听区分"占用 / 空闲"；已预留但没启用的块会显示成空闲。
        </div>
      )}
    </section>
  );
}

export default function Capacity() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { data, error } = useCapacity(id);
  const { servers } = useLiveServers();
  const history = useHistory(id);
  const now = useNow();
  const back = () => navigate(`/server/${id}`);

  if (data === null) {
    return (
      <div className="loading" role="status">
        <p>这个节点没有容量数据</p>
        <BackButton onClick={back} />
      </div>
    );
  }
  if (data === undefined) {
    return (
      <div className="loading" role={error ? "alert" : "status"}>
        {error ? <p>容量数据加载失败（{error}），30 秒后自动重试</p> : "正在加载容量数据…"}
        {error && <BackButton onClick={back} />}
      </div>
    );
  }

  const live = servers.find((s) => String(s.id) === String(id)) ?? null;
  const view = deriveView(data, live, now);
  return (
    <div className="cap">
      <Header view={view} onBack={back} />
      <Verdict cells={view.verdict} />
      <div className="grid">
        <Headroom view={view} />
        <Traffic t={view.traffic} history={history} />
        <ProjectsPanel view={view} />
        <Addresses rows={view.addr} sites={view.sites} />
        <Ledger l={view.ledger} />
        <PortsPanel view={view} />
      </div>
      <div className="foot">
        <span>只读页面：只显示、不改动任何项目 / 防火墙 / nginx。</span>
        <span>防火墙结论来自本机规则推断（ufw + 端口封锁规则），上线时用外部真实连接抽检核对。</span>
      </div>
    </div>
  );
}
