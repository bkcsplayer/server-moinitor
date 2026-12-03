// Device image selection. Dependency-free on purpose so deviceImage.test.mjs
// runs under plain `node --test` without a bundler or test framework.

export const DEVICE_FALLBACK = "/devices/device-minipc.png";

export function deviceImage(server) {
  const key = server.key || "";
  // Vendor photos are gitignored; Detail.jsx falls back to DEVICE_FALLBACK on load error.
  if (key.includes("aitop")) return "/devices/device-ai-top-atom.jpg";
  if (key.includes("macstudio")) return "/devices/device-mac-studio.jpg";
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
  return DEVICE_FALLBACK;
}

export function onDeviceImageError(event) {
  const img = event.currentTarget;
  // Guard: if the fallback itself fails to load, do not reassign (endless reload loop).
  if (!img.src.endsWith(DEVICE_FALLBACK)) img.src = DEVICE_FALLBACK;
}
