// Run: node --test frontend/src/staleness.test.mjs
// (name the file, not the dir -- the dir holds .jsx that needs a bundler)
//
// Guards the three-state contract. The bug this replaces collapsed "stale with
// no timestamp" into "current", which silently un-marked exactly the rows whose
// freshness could not be proven.

import assert from "node:assert/strict";
import { test } from "node:test";

import { formatAge, staleAgeOf } from "./staleness.js";

test("staleAgeOf: current ingest is false, not 0", () => {
  assert.equal(staleAgeOf({ ingest_stale: false, ingest_age: 42 }), false);
  // 0 is falsy but a legitimate "current" age -- must not be confused with false.
  assert.equal(staleAgeOf({ ingest_stale: false, ingest_age: 0 }), false);
});

test("staleAgeOf: stale ingest returns its age", () => {
  assert.equal(staleAgeOf({ ingest_stale: true, ingest_age: 1296000 }), 1296000);
});

test("staleAgeOf: stale with unknown age is null, never false", () => {
  assert.equal(staleAgeOf({ ingest_stale: true, ingest_age: null }), null);
  assert.equal(staleAgeOf({ ingest_stale: true }), null);
});

test("staleAgeOf: rows without ingest fields are not stale", () => {
  assert.equal(staleAgeOf({}), false);
  assert.equal(staleAgeOf(null), false);
  assert.equal(staleAgeOf(undefined), false);
});

test("staleAgeOf: a stale age of 0 stays markable", () => {
  // Right at the boundary the backend can hand back 0; it is stale-flagged, so
  // it must not read as false.
  assert.equal(staleAgeOf({ ingest_stale: true, ingest_age: 0 }), 0);
});

test("formatAge: scales across units", () => {
  assert.equal(formatAge(0), "0 秒前");
  assert.equal(formatAge(45), "45 秒前");
  assert.equal(formatAge(90), "1 分钟前");
  assert.equal(formatAge(3600), "1 小时前");
  assert.equal(formatAge(86400), "1 天前");
  assert.equal(formatAge(15 * 86400), "15 天前");
});

test("formatAge: unknown age says so instead of claiming zero", () => {
  assert.equal(formatAge(null), "时间未知");
  assert.equal(formatAge(undefined), "时间未知");
});

test("formatAge: negative clock skew never renders a negative age", () => {
  assert.equal(formatAge(-5), "0 秒前");
});
