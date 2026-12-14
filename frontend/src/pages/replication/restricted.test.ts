import { describe, expect, it } from "vitest";
import { hostReach, isTrue, snapshotsBlocked } from "./restricted";

const R = { restricted: "true" };

describe("whether a project's instances could reach the hosts", () => {
  it("says why, or nothing when it's confined", () => {
    expect(hostReach(undefined)).toBe("unknown");
    expect(hostReach({})).toBe("isn't restricted");
    expect(hostReach({ restricted: "false" })).toBe("isn't restricted");
    expect(hostReach(R)).toBe("");
    expect(hostReach({ restricted: "1" })).toBe(""); // as LXD reads it
    expect(hostReach({ ...R, "restricted.devices.disk": "allow", "restricted.devices.disk.paths": "/srv" })).toBe("");
    expect(hostReach({ ...R, "restricted.containers.privilege": "isolated" })).toBe("");
  });

  it.each([
    ["restricted.containers.privilege", "allow"],
    ["restricted.containers.nesting", "allow"],
    ["restricted.containers.lowlevel", "allow"],
    ["restricted.virtual-machines.lowlevel", "allow"],
    ["restricted.devices.disk", "allow"],
    ["restricted.devices.nic", "allow"],
    ["restricted.devices.gpu", "allow"],
    ["restricted.devices.usb", "allow"],
    ["restricted.devices.pci", "allow"],
    ["restricted.devices.infiniband", "allow"],
    ["restricted.devices.unix-char", "allow"],
    ["restricted.devices.unix-block", "allow"],
    ["restricted.devices.unix-hotplug", "allow"],
    ["restricted.devices.proxy", "allow"],
    ["restricted.containers.interception", "full"],
    ["restricted.idmap.uid", "0-100"],
    ["restricted.idmap.gid", "0-100"],
  ])("%s=%s reaches the host", (key, value) => {
    expect(hostReach({ ...R, [key]: value })).toMatch(/^is restricted but allows /);
  });

  it("knows LXD's booleans and a blocked project's snapshots", () => {
    expect(["true", "1", "YES", "on"].every(isTrue)).toBe(true);
    expect(["false", "", "0", undefined].some(isTrue)).toBe(false);
    expect(snapshotsBlocked(R)).toBe(true);
    expect(snapshotsBlocked({ ...R, "restricted.snapshots": "allow" })).toBe(false);
    expect(snapshotsBlocked({})).toBe(false);
    expect(snapshotsBlocked(undefined)).toBe(false);
  });
});
