/** Atlas-style SVG icons for the detail cockpit. */

const stroke = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round",
  strokeLinejoin: "round",
};

export function IconCpu({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="7" y="7" width="10" height="10" rx="1.5" {...stroke} />
      <path d="M9 1v3M12 1v3M15 1v3M9 20v3M12 20v3M15 20v3M1 9h3M1 12h3M1 15h3M20 9h3M20 12h3M20 15h3" {...stroke} />
      <rect x="10" y="10" width="4" height="4" rx="0.5" fill="currentColor" stroke="none" opacity="0.85" />
    </svg>
  );
}

export function IconMem({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="7" width="18" height="10" rx="1.5" {...stroke} />
      <path d="M6 17v2M9 17v2M12 17v2M15 17v2M18 17v2" {...stroke} />
      <path d="M7 10h2M11 10h2M15 10h2" {...stroke} />
    </svg>
  );
}

export function IconNet({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 18c3.5-3.5 10.5-3.5 14 0" {...stroke} />
      <path d="M8 14c2.2-2.2 5.8-2.2 8 0" {...stroke} />
      <path d="M11 10c.9-.9 2.1-.9 3 0" {...stroke} />
      <circle cx="12" cy="20" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function IconTemp({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M10 14.5V5.5a2 2 0 1 1 4 0v9" {...stroke} />
      <circle cx="12" cy="17.5" r="3.2" {...stroke} />
      <path d="M12 8.5v6" {...stroke} />
    </svg>
  );
}

export function IconOverview({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="3" width="8" height="8" rx="1.5" {...stroke} />
      <rect x="13" y="3" width="8" height="8" rx="1.5" {...stroke} />
      <rect x="3" y="13" width="8" height="8" rx="1.5" {...stroke} />
      <rect x="13" y="13" width="8" height="8" rx="1.5" {...stroke} />
    </svg>
  );
}

export function IconStorage({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M4 7h16v4H4zM4 13h16v4H4z" {...stroke} />
      <circle cx="7" cy="9" r="1" fill="currentColor" stroke="none" />
      <circle cx="7" cy="15" r="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function IconGlobe({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" {...stroke} />
      <path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18" {...stroke} />
    </svg>
  );
}

export function IconCompute({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="4" y="4" width="16" height="12" rx="2" {...stroke} />
      <path d="M8 20h8M12 16v4" {...stroke} />
      <path d="M8 9h8M8 12h5" {...stroke} />
    </svg>
  );
}

export function IconLogs({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7 3h8l4 4v14a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" {...stroke} />
      <path d="M15 3v4h4M9 12h6M9 16h6" {...stroke} />
    </svg>
  );
}

export function IconSettings({ size = 20 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="3" {...stroke} />
      <path
        d="M12 2.5v2.2M12 19.3v2.2M4.5 12H2.3M21.7 12h-2.2M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M5.6 18.4l1.6-1.6M16.8 7.2l1.6-1.6"
        {...stroke}
      />
    </svg>
  );
}

export function IconLan({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M8 16v-3h8v3" {...stroke} />
      <rect x="5" y="16" width="14" height="4" rx="1" {...stroke} />
      <path d="M12 13V8" {...stroke} />
      <circle cx="12" cy="6" r="2" {...stroke} />
    </svg>
  );
}

export function IconWifi({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 12.5c3.9-3.9 10.1-3.9 14 0" {...stroke} />
      <path d="M8.2 15.5c2.1-2.1 5.5-2.1 7.6 0" {...stroke} />
      <circle cx="12" cy="18.5" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function IconDocker({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="10" width="4" height="3.5" rx="0.4" {...stroke} />
      <rect x="8" y="10" width="4" height="3.5" rx="0.4" {...stroke} />
      <rect x="13" y="10" width="4" height="3.5" rx="0.4" {...stroke} />
      <rect x="8" y="5.5" width="4" height="3.5" rx="0.4" {...stroke} />
      <rect x="13" y="5.5" width="4" height="3.5" rx="0.4" {...stroke} />
      <path d="M3 14.5h16c1.2 0 2.5-.8 3-2-.8 2.8-2.8 4-5.5 4H4.5" {...stroke} />
    </svg>
  );
}

export function IconFolder({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 7.5A1.5 1.5 0 0 1 4.5 6H9l2 2h8.5A1.5 1.5 0 0 1 21 9.5v8A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5v-10z" {...stroke} />
    </svg>
  );
}

export function IconCloud({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7.5 18h10a4 4 0 0 0 .3-8 5.5 5.5 0 0 0-10.6 1.6A3.5 3.5 0 0 0 7.5 18z" {...stroke} />
    </svg>
  );
}

export function IconDownload({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 4v10M8 10l4 4 4-4" {...stroke} />
      <path d="M5 18h14" {...stroke} />
    </svg>
  );
}

export function IconGpu({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="6" width="18" height="12" rx="2" {...stroke} />
      <circle cx="9" cy="12" r="2.5" {...stroke} />
      <path d="M14 10h4M14 14h4" {...stroke} />
    </svg>
  );
}

export function IconService({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="3" {...stroke} />
      <path d="M12 5v2M12 17v2M5 12h2M17 12h2" {...stroke} />
    </svg>
  );
}

export function IconHdd({ size = 14 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="3" y="6" width="18" height="12" rx="2" {...stroke} />
      <circle cx="8" cy="12" r="1.4" fill="currentColor" stroke="none" />
      <path d="M13 10h5M13 14h3" {...stroke} />
    </svg>
  );
}

export function IconCheck({ size = 12 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M5 13l4 4L19 7" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function IconPool({ size = 16 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <ellipse cx="12" cy="7" rx="8" ry="3" {...stroke} />
      <path d="M4 7v5c0 1.7 3.6 3 8 3s8-1.3 8-3V7" {...stroke} />
      <path d="M4 12v5c0 1.7 3.6 3 8 3s8-1.3 8-3v-5" {...stroke} />
    </svg>
  );
}

export function metricIcon(kind) {
  const map = { cpu: IconCpu, mem: IconMem, net: IconNet, temp: IconTemp };
  const Comp = map[kind] || IconService;
  return <Comp />;
}

export function tabIcon(id) {
  const map = {
    overview: IconOverview,
    storage: IconStorage,
    network: IconGlobe,
    compute: IconCompute,
    logs: IconLogs,
    settings: IconSettings,
  };
  const Comp = map[id] || IconService;
  return <Comp />;
}

export function serviceIcon(name = "") {
  const n = String(name).toLowerCase();
  if (n.includes("docker")) return <IconDocker />;
  if (n.includes("smb") || n.includes("cifs") || n.includes("nfs") || n.includes("samba")) {
    return <IconFolder />;
  }
  if (n.includes("nextcloud") || n.includes("cloud") || n.includes("minio")) {
    return <IconCloud />;
  }
  if (n.includes("download") || n.includes("aria") || n.includes("qbittorrent") || n.includes("transmission")) {
    return <IconDownload />;
  }
  if (n.includes("gpu") || n.includes("nvidia") || n.includes("cuda")) return <IconGpu />;
  if (n.includes("nginx") || n.includes("caddy") || n.includes("apache")) return <IconGlobe />;
  if (n.includes("tailscale") || n.includes("wireguard") || n.includes("netz")) return <IconWifi />;
  return <IconService />;
}
