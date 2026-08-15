// Ingest staleness helpers. Dependency-free on purpose so staleness.test.mjs
// can run them under plain `node --test` without a bundler or test framework.

/**
 * Staleness of a server row's agent ingest, as a single value callers can pass
 * straight to a marker. Three states, because "stale with no timestamp" must
 * not collapse into "current":
 *   false  -> ingest is current (or absent) -- nothing to mark
 *   number -> stale, this many seconds old
 *   null   -> stale, age unknown
 * @param {{ingest_stale?: boolean, ingest_age?: number|null}|null|undefined} row
 * @returns {false|number|null}
 */
export function staleAgeOf(row) {
  if (!row?.ingest_stale) return false;
  return row.ingest_age ?? null;
}

/**
 * How old a data point is, phrased for a staleness marker: "15 天前".
 * null age means the payload carried no timestamp -- unknown, never "fresh".
 * @param {number|null|undefined} seconds
 * @returns {string}
 */
export function formatAge(seconds) {
  if (seconds == null) return "时间未知";
  const total = Math.max(Math.floor(Number(seconds) || 0), 0);
  if (total < 60) return `${total} 秒前`;
  const minutes = Math.floor(total / 60);
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}
