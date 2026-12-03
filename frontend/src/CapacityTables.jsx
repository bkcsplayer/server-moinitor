import { useState } from "react";
import { filterPorts, filterProjects, fmtBytes, sortProjects } from "./capacityModel";

const isActivateKey = (e) => e.key === "Enter" || e.key === " ";

function FilterChips({ label, options, counts, value, onChange }) {
  return (
    <div className="right toolbar" role="group" aria-label={label}>
      {options.map(([key, text]) => (
        <button className="fchip" type="button" key={key} aria-pressed={value === key} onClick={() => onChange(key)}>
          {text}
          <span className="c">{counts[key] ?? 0}</span>
        </button>
      ))}
    </div>
  );
}

function EmptyRow({ cols }) {
  return (
    <tr>
      <td colSpan={cols} className="muted">
        没有符合条件的行
      </td>
    </tr>
  );
}

const PROJECT_FILTERS = [
  ["all", "全部"],
  ["bad", "有问题"],
  ["cert", "证书 ≤14 天"],
];
const SORT_COLS = [
  ["ms", "响应"],
  ["cert", "证书剩余"],
  ["cpu", "CPU"],
  ["mem", "内存"],
  ["disk", "磁盘"],
  ["db", "库"],
];

function SortHeader({ col, text, sort, onSort }) {
  const active = sort.key === col;
  const arrow = active ? (sort.dir < 0 ? "↓" : "↑") : "↕";
  return (
    <th
      scope="col"
      className="r sortable"
      tabIndex={0}
      aria-sort={active ? (sort.dir < 0 ? "descending" : "ascending") : undefined}
      onClick={() => onSort(col)}
      onKeyDown={(e) => {
        if (!isActivateKey(e)) return;
        e.preventDefault();
        onSort(col);
      }}
    >
      {text}
      <span className="arr">{arrow}</span>
    </th>
  );
}

function ListOr({ items, empty, itemClass }) {
  if (!items.length) return <li className="muted">{empty}</li>;
  return items.map((x, i) => (
    <li key={i} className={itemClass}>
      {x}
    </li>
  ));
}

function ProjectRow({ p, maxMem, open, onToggle }) {
  const memPct = maxMem ? Math.round(((p.mem ?? 0) / maxMem) * 100) : 0;
  const certStyle = p.certCls ? { color: `var(--${p.certCls})` } : undefined;
  return (
    <>
      <tr
        className={p.cls ? `row ${p.cls}` : "row"}
        tabIndex={0}
        aria-expanded={open}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (!isActivateKey(e)) return;
          e.preventDefault();
          onToggle();
        }}
      >
        <td>
          <span className="chev">›</span>
          <span className={`dot ${p.status}`} role="img" aria-label={p.statusLabel}></span>{" "}
          <span className="pname">{p.name}</span>
        </td>
        <td>
          <div className="domains">
            {p.domains.map((d, i) => (
              <span key={i}>{d}</span>
            ))}
          </div>
        </td>
        <td>
          {p.run}
          {p.restarts > 0 && (
            <>
              {" "}
              <span className="sub">· 重启 {p.restarts}</span>
            </>
          )}
        </td>
        <td>
          {p.http ? <span className={`tag ${p.http.cls}${/^\d/.test(p.http.text) ? " num" : ""}`}>{p.http.text}</span> : <span className="muted">—</span>}
        </td>
        <td className="r num">{p.ms != null ? `${p.ms} ms` : "—"}</td>
        <td className="r">
          {p.cert != null ? (
            <span className="num" style={certStyle}>
              {p.cert} 天
            </span>
          ) : (
            <span className="muted">—</span>
          )}
        </td>
        <td className="r num">{p.cpu != null ? p.cpu.toFixed(2) : "—"}</td>
        <td className="r num">
          {p.memText}
          <span className="minibar">
            <span style={{ width: `${memPct}%` }}></span>
          </span>
        </td>
        <td className="r num">{fmtBytes(p.disk)}</td>
        <td className="r num">{fmtBytes(p.db)}</td>
      </tr>
      <tr className="expand" hidden={!open}>
        <td colSpan={10}>
          <div className="expand-grid">
            <div>
              <h4>容器 / 进程</h4>
              <ul>
                <ListOr items={p.parts.c} empty="无" />
              </ul>
            </div>
            <div>
              <h4>监听端口</h4>
              <ul>
                <ListOr items={p.parts.p} empty="无" itemClass="num" />
              </ul>
            </div>
            <div>
              <h4>共享库</h4>
              <ul>
                <ListOr items={p.parts.db} empty="不用共享库" />
              </ul>
            </div>
          </div>
        </td>
      </tr>
    </>
  );
}

function OrphanCards({ o }) {
  return (
    <div className="orphans" role="group" aria-label="孤儿">
      <div className="orphan">
        <h3>
          没有域名的容器 / 进程 <span className="num">{o.workloads.length}</span>
        </h3>
        <ul>
          {o.workloads.length ? (
            o.workloads.map((w, i) => (
              <li key={i}>
                <span>{w.name}</span>
                <span className={w.isNum ? "muted num" : "muted"}>{w.text}</span>
              </li>
            ))
          ) : (
            <li className="muted">无</li>
          )}
        </ul>
      </div>
      <div className="orphan">
        <h3>
          没有后端的域名 <span className="num">{o.domains.length}</span>
        </h3>
        <ul>
          {o.domains.length ? (
            o.domains.map((d, i) => (
              <li key={i}>
                <span>{d.name}</span>
                <span className="muted">{d.text}</span>
              </li>
            ))
          ) : (
            <li className="muted">无</li>
          )}
        </ul>
      </div>
      <div className="orphan">
        <h3>
          配置残留 <span className="num">{o.residueCount}</span>
        </h3>
        <ul>
          <li>
            <span>
              nginx <span className="num">.bak</span> 配置
            </span>
            <span className="muted num">{o.bak} 份</span>
          </li>
          {o.dbs.map((d, i) => (
            <li key={i}>
              <span>{d.label}</span>
              <span className="muted num">{d.value}</span>
            </li>
          ))}
        </ul>
        <div className="hint">只列出、不改动——清不清理由所有者拍板。</div>
      </div>
    </div>
  );
}

export function ProjectsPanel({ view }) {
  const [filter, setFilter] = useState("all");
  const [sort, setSort] = useState({ key: null, dir: 1 });
  const [expanded, setExpanded] = useState(() => new Set());
  const onSort = (key) => setSort((s) => ({ key, dir: s.key === key ? -s.dir : -1 }));
  const toggle = (name) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  const rows = sortProjects(filterProjects(view.projects, filter), sort.key, sort.dir);
  return (
    <section className="panel span-12" aria-labelledby="h-proj">
      <div className="panel-head">
        <h2 id="h-proj">项目</h2>
        <span className="q">上了什么 · 在不在跑 · 健不健康 · 各吃多少 · 默认问题优先，点列头排序</span>
        <FilterChips label="筛选项目" options={PROJECT_FILTERS} counts={view.projectCounts} value={filter} onChange={setFilter} />
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">项目</th>
              <th scope="col">域名</th>
              <th scope="col">运行</th>
              <th scope="col">HTTP</th>
              {SORT_COLS.map(([col, text]) => (
                <SortHeader key={col} col={col} text={text} sort={sort} onSort={onSort} />
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.length ? (
              rows.map((p, i) => (
                <ProjectRow key={`${p.name}-${i}`} p={p} maxMem={view.maxMem} open={expanded.has(p.name)} onToggle={() => toggle(p.name)} />
              ))
            ) : (
              <EmptyRow cols={10} />
            )}
          </tbody>
        </table>
      </div>
      <OrphanCards o={view.orphans} />
    </section>
  );
}

const PORT_FILTERS = [
  ["all", "全部"],
  ["any", "全部网卡"],
  ["public", "公网可达"],
  ["flag", "需留意"],
];

function PortRow({ r }) {
  return (
    <tr className={r.cls || undefined}>
      <td className="r num">
        <b>{r.port ?? "—"}</b>
      </td>
      <td className="muted">{r.proto}</td>
      <td>
        <span className={r.scopeCls}>{r.scopeLabel}</span>
      </td>
      <td>
        <span className={r.v4.cls}>{r.v4.text}</span>
      </td>
      <td>
        <span className={r.v6.cls}>{r.v6.text}</span>
      </td>
      <td>
        {r.owner}
        {r.expectedTag && (
          <>
            {" "}
            <span className="tag">预期开放</span>
          </>
        )}
      </td>
      <td className="muted">{r.project}</td>
    </tr>
  );
}

export function PortsPanel({ view }) {
  const [filter, setFilter] = useState("all");
  const rows = filterPorts(view.ports, filter);
  return (
    <section className="panel span-12" aria-labelledby="h-ports">
      <div className="panel-head">
        <h2 id="h-ports">监听端口</h2>
        <span className="q">绑在哪 ≠ 公网能不能进，分开看</span>
        <FilterChips label="筛选端口" options={PORT_FILTERS} counts={view.portCounts} value={filter} onChange={setFilter} />
      </div>
      <div className="legend" style={{ marginBottom: "2px" }}>
        <span>
          <i style={{ background: "var(--warn)" }}></i>黄：绑全部网卡，但防火墙没放行公网（靠防火墙挡着）
        </span>
        <span>
          <i style={{ background: "var(--crit)" }}></i>红：公网可达，且不是 22 / 80 / 443
        </span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col" className="r">
                端口
              </th>
              <th scope="col">协议</th>
              <th scope="col">绑定范围</th>
              <th scope="col">公网 IPv4</th>
              <th scope="col">公网 IPv6</th>
              <th scope="col">归属</th>
              <th scope="col">所属项目</th>
            </tr>
          </thead>
          <tbody>
            {rows.length ? rows.map((r, i) => <PortRow key={`${r.port}-${r.proto}-${i}`} r={r} />) : <EmptyRow cols={7} />}
          </tbody>
        </table>
      </div>
    </section>
  );
}
