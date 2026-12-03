// Run: node --test frontend/src/capacityModel.test.mjs
// Expected values are literals from STEPS.md (hand-computed), never recomputed here.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  deriveView,
  fmtBytes,
  fmtMem,
  ledger,
  median,
  memBar,
  portRowClass,
  projectStatus,
  trafficView,
} from "./capacityModel.js";

const GiB = 2 ** 30;
const MiB = 2 ** 20;
const readRepo = (rel) => readFileSync(new URL(`../../${rel}`, import.meta.url), "utf8");

test("fmtBytes: decimal units, null is a dash", () => {
  assert.equal(fmtBytes(412e9), "412 GB");
  assert.equal(fmtBytes(14.6e9), "14.6 GB");
  assert.equal(fmtBytes(5e12), "5 TB");
  assert.equal(fmtBytes(640e6), "640 MB");
  assert.equal(fmtBytes(null), "—");
});

test("fmtMem: binary math labelled MB/GB", () => {
  assert.equal(fmtMem(954204160), "910 MB");
});

test("median: even count averages the middle two", () => {
  assert.equal(median([1, 2, 3, 10].map((g) => g * 2 ** 30)), 2.5 * 2 ** 30);
});

test("memBar: page cache never counts as used", () => {
  const m = memBar({ mem_total: 8 * GiB, mem_available: 6 * GiB, mem_free: 2 * GiB });
  assert.equal(m.app, 2 * GiB);
  assert.equal(m.cache, 4 * GiB);
  assert.equal(m.reserve, GiB);
  assert.equal(m.room, 5 * GiB);
  assert.deepEqual(m.pct, { app: 25, cache: 50, reserve: 12.5 });
});

const proj = (over = {}, dom = {}) => ({
  kind: "compose",
  running: 2,
  expected: 2,
  unhealthy: 0,
  pm2_status: null,
  domains: [{ http: 200, cert_days: 61, error: null, ...dom }],
  ...over,
});

test("projectStatus: ten cases with off > crit > warn > ok", () => {
  assert.equal(projectStatus(proj()), "ok");
  assert.equal(projectStatus(proj({}, { cert_days: 9 })), "warn");
  assert.equal(projectStatus(proj({}, { http: 502 })), "crit");
  assert.equal(projectStatus(proj({}, { http: null, error: "timeout" })), "crit");
  assert.equal(projectStatus(proj({ running: 0, expected: 2 }, { http: 503 })), "off");
  assert.equal(projectStatus(proj({ kind: "static", running: 0, expected: 0 })), "ok");
  assert.equal(projectStatus(proj({ unhealthy: 1 })), "crit");
  assert.equal(projectStatus(proj({ running: 1, expected: 2 })), "warn");
  assert.equal(projectStatus(proj({}, { http: 404 })), "ok");
  assert.equal(
    projectStatus(proj({ kind: "pm2", running: 0, expected: 1, pm2_status: "stopped" })),
    "off",
  );
});

test("portRowClass: red for public non-common, yellow for firewall-only", () => {
  const row = (port, scope, v4, v6) => portRowClass({ port, scope, v4, v6 });
  assert.equal(row(22, "any", "open", "open"), "");
  assert.equal(row(6380, "any", "open", "blocked"), "row-crit");
  assert.equal(row(5830, "any", "blocked", "unknown"), "row-warn");
  assert.equal(row(8008, "ts", "na", "na"), "");
  assert.equal(row(5432, "lo", "na", "na"), "");
  assert.equal(row(9000, "any", "blocked", "open"), "row-crit");
  assert.equal(row(443, "any", "na", "open"), "");
  assert.equal(row(7000, "addr", "na", "na"), "");
});

test("ledger: used > reserved > free per 10-port block", () => {
  const ports = [
    { port: 5800, project: "A" },
    { port: 5801, project: "B" },
    { port: 5804, project: "A" },
    { port: 5850, project: null, owner: "proc" },
  ];
  const resv = { entries: [{ start: 5820, end: 5822, name: "X" }], skipped: 0 };
  const a = ledger(ports, resv);
  assert.equal(a.used, 2);
  assert.equal(a.reserved, 1);
  assert.equal(a.free, 7);
  assert.equal(a.blocks.find((b) => b.start === 5800).who, "A · B");
  const b = ledger(ports, null);
  assert.equal(b.used, 2);
  assert.equal(b.free, 8);
});

test("trafficView: outbound basis by default, projection on the same basis", () => {
  const traffic = { since: "2026-11-21", month_rx: 20e9, month_tx: 30e9 };
  const nowMs = Date.UTC(2026, 10, 26);
  const out = trafficView(traffic, { quota_bytes: 1e12, quota_basis: "out" }, nowMs);
  assert.equal(out.pct, 3);
  assert.equal(out.projected, 60e9);
  assert.equal(out.used, 50e9);
  assert.equal(out.sinceLabel, "自 11-21 起统计");
  const both = trafficView(traffic, { quota_bytes: 1e12, quota_basis: "both" }, nowMs);
  assert.equal(both.pct, 5);
  assert.equal(both.projected, 100e9);
  assert.equal(trafficView(traffic, { quota_bytes: null, quota_basis: "out" }, nowMs).pct, null);
  assert.equal(trafficView(traffic, { quota_bytes: 1e12 }, nowMs).pct, 3);
  const none = trafficView(null, { quota_bytes: 1e12, quota_basis: "out" }, nowMs);
  assert.equal(none.pct, null);
  assert.equal(none.used, null);
});

test("deriveView: room and headroom estimate from running projects", () => {
  const p = (mem, cpu, disk) => ({ kind: "compose", running: 1, expected: 1, mem_bytes: mem, cpu, disk_bytes: disk });
  const resp = {
    capacity: {
      schema: 1,
      host: { cpus: 4, mem_total: 8 * GiB, mem_available: 6 * GiB, mem_free: 2 * GiB, disk_free: 100e9 },
      projects: [p(512 * MiB, 0.1, 1e9), p(GiB, 0.2, 2e9), p(2 * GiB, 0.5, 10e9)],
    },
    traffic: null,
    peaks: null,
  };
  const v = deriveView(resp, { cpu: 25 }, Date.UTC(2026, 10, 26));
  assert.equal(v.room.mem, 5 * GiB);
  assert.equal(v.room.cpu, 3);
  assert.equal(v.estimate.n, 5);
  assert.equal(v.estimate.tight, "mem");
});

test("deriveView: sparse document does not throw", () => {
  const v = deriveView({ capacity: { schema: 1, host: {} } }, null, Date.UTC(2026, 10, 26));
  assert.deepEqual(v.projects, []);
});

test("deriveView: seeded mock document sorts problems first", () => {
  const doc = JSON.parse(readRepo("backend/capacity_mock.json"));
  const v = deriveView({ capacity: doc, traffic: null, peaks: null }, null, Date.UTC(2026, 10, 26));
  assert.equal(v.projects.length, 18);
  assert.equal(v.projects[0].name, "Mock-shop");
  assert.equal(v.projects[0].status, "crit");
  assert.equal(v.ports[0].port, 6380);
  assert.equal(v.ports[0].cls, "row-crit");
});

test("markup covers mockup classes", () => {
  const html = readRepo("design/mockups/v2.html");
  const body = html.slice(html.indexOf("<body>"));
  const tokens = new Set();
  for (const m of body.matchAll(/class="([^"]*)"/g)) {
    // Drop ${...} template expressions from the mockup script: JS variables, not classes.
    for (const t of m[1].replace(/\$\{[^}]*\}/g, " ").split(/\s+/)) {
      if (/^[A-Za-z][A-Za-z0-9-]*$/.test(t) && t !== "demo-bar" && t !== "container") tokens.add(t);
    }
  }
  const src = ["Capacity.jsx", "CapacityTables.jsx", "capacityModel.js"]
    .map((f) => readRepo(`frontend/src/${f}`))
    .join("\n");
  const missing = [...tokens].filter((t) => !new RegExp(`(?<![A-Za-z0-9-])${t}(?![A-Za-z0-9-])`).test(src));
  assert.ok(tokens.size > 40, `only ${tokens.size} tokens collected`);
  assert.deepEqual(missing, []);
});

test("capacity css is scoped", () => {
  const css = readRepo("frontend/src/capacity.css").replace(/\/\*[\s\S]*?\*\//g, "");
  const bad = [];
  for (const m of css.matchAll(/([^{}]+)\{/g)) {
    for (const p of m[1].split(",").map((x) => x.trim()).filter(Boolean)) {
      if (p.startsWith("@") || p === "from" || p === "to" || /^\d+%$/.test(p)) continue;
      if (!p.startsWith(".cap")) bad.push(p);
    }
  }
  assert.deepEqual(bad, []);
});

test("trafficView: no month-end projection before 72 hours of data", () => {
  const traffic = { since: "2026-11-21", month_rx: 20e9, month_tx: 30e9 };
  const plan = { quota_bytes: 1e12, quota_basis: "out" };
  const early = trafficView(traffic, plan, Date.UTC(2026, 10, 23, 23));
  assert.equal(early.projected, null);
  assert.equal(early.pct, 3);
  assert.equal(trafficView(traffic, plan, Date.UTC(2026, 10, 24)).projected, 100e9);
});

test("portRowClass: tailscaled udp is expected-open, keyed on the process (A5)", () => {
  const ts = { port: 41641, proto: "udp", scope: "any", v4: "open", v6: "open", owner: "tailscaled", owner_type: "process" };
  assert.equal(portRowClass(ts), "");
  assert.equal(portRowClass({ ...ts, owner: "someproc" }), "row-crit");
  assert.equal(portRowClass({ ...ts, proto: "tcp" }), "row-crit");
  const view = (row) => deriveView({ capacity: { schema: 1, host: {}, ports: [row] } }, null, Date.UTC(2026, 10, 26));
  const calm = view(ts);
  assert.equal(calm.ports[0].cls, "");
  assert.equal(calm.ports[0].v4.text, "放行");
  assert.equal(calm.ports[0].expectedTag, true);
  assert.equal(calm.verdict[5].cls, "");
  assert.equal(calm.verdict[5].s, "没有非常规端口公网可达");
  const red = view({ ...ts, owner: "someproc" });
  assert.equal(red.verdict[5].cls, "is-crit");
  assert.equal(red.verdict[5].s, "1 个非常规端口公网可达");
});
