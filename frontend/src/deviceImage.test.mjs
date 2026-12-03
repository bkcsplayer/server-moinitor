// Run: node --test frontend/src/deviceImage.test.mjs
// Synthetic keys only -- never real node names (public repo).

import assert from "node:assert/strict";
import { test } from "node:test";

import { DEVICE_FALLBACK, deviceImage, onDeviceImageError } from "./deviceImage.js";

test("aitop key maps to the AI TOP ATOM photo", () => {
  assert.equal(deviceImage({ key: "loc-arm-vendor-aitop-test" }), "/devices/device-ai-top-atom.jpg");
});

test("macstudio key maps to the Mac Studio photo", () => {
  assert.equal(deviceImage({ key: "loc-arm-vendor-macstudio-test" }), "/devices/device-mac-studio.jpg");
});

test("unmatched or missing key falls back to the mini PC image", () => {
  assert.equal(deviceImage({ key: "unmatched-key" }), "/devices/device-minipc.png");
  assert.equal(deviceImage({}), "/devices/device-minipc.png");
});

test("existing mappings are unchanged", () => {
  assert.equal(deviceImage({ key: "loc-x86-m910q-test" }), "/devices/device-m910q.jpg");
  assert.equal(deviceImage({ key: "vps-test" }), "/devices/device-cloud.png");
  assert.equal(deviceImage({ key: "edge-box", group: "cloud" }), "/devices/device-cloud.png");
  assert.equal(deviceImage({ key: "loc-x86-syno-test" }), "/devices/device-nas.png");
});

test("DEVICE_FALLBACK is the mini PC image", () => {
  assert.equal(DEVICE_FALLBACK, "/devices/device-minipc.png");
});

test("onDeviceImageError swaps a failed photo for the fallback", () => {
  const img = { src: "http://dash.example/devices/device-mac-studio.jpg" };
  onDeviceImageError({ currentTarget: img });
  assert.equal(img.src, "/devices/device-minipc.png");
});

test("onDeviceImageError does not reassign when the fallback itself failed", () => {
  const img = { src: "http://dash.example/devices/device-minipc.png" };
  onDeviceImageError({ currentTarget: img });
  assert.equal(img.src, "http://dash.example/devices/device-minipc.png");
});
