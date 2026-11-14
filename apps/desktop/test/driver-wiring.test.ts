import { afterEach, describe, expect, it, vi } from "vitest";
import { driverHandlerFor, driverProjects, enableGodMode } from "../src/driver/wiring.js";

afterEach(() => enableGodMode(undefined));
const port = (running = true) => ({
  root: "/work/crucible", running: () => running,
  facts: vi.fn(async () => ({ setUp: true, role: "owner" as const, trusted: true })),
  wake: vi.fn(async () => {}), request: vi.fn(async () => ({ status: 200, body: {} })),
  processId: vi.fn(async () => "proc-1"), refreshed: vi.fn(),
});

describe("god mode wiring", () => {
  it("lists every recent project except god mode's own, delegating to its host", async () => {
    const live = port();
    const projects = driverProjects({
      recents: [{ id: "a", name: "crucible", root: "/work/crucible" }, { id: "g", name: "God mode", root: "/profile/driver/God mode" },
        { id: "c", name: "site", root: "/work/site" }],
      hostOf: id => id === "a" ? { driverPort: () => live } : undefined,
      isDriver: root => root === "/profile/driver/God mode",
    });
    expect(projects.map(p => [p.id, p.name, p.root, p.open(), p.running()])).toEqual([
      ["a", "crucible", "/work/crucible", true, true], ["c", "site", "/work/site", false, false]]);
    await projects[0]!.request("GET", "/v1/chat/threads", { query: { workspace: "/work/crucible" } });
    expect(live.request).toHaveBeenCalledWith("GET", "/v1/chat/threads", { query: { workspace: "/work/crucible" } });
    expect(await projects[0]!.processId()).toBe("proc-1");
    projects[0]!.refreshed(); expect(live.refreshed).toHaveBeenCalledOnce();
  });

  it("a project with no host is not open and says so when asked for anything", async () => {
    const [closed] = driverProjects({ recents: [{ id: "c", name: "site", root: "/work/site" }], hostOf: () => undefined, isDriver: () => false });
    const sentence = "site is not open; open it in the app first.";
    await expect(closed!.facts()).rejects.toThrow(sentence);
    await expect(closed!.wake()).rejects.toThrow(sentence);
    await expect(closed!.request("GET", "/v1/chat/threads")).rejects.toThrow(sentence);
    await expect(closed!.processId()).rejects.toThrow(sentence);
    expect(() => closed!.refreshed()).not.toThrow();
  });

  it("a host that goes away between calls is seen as closed, not as the old one", async () => {
    let host: { driverPort: () => ReturnType<typeof port> } | undefined = { driverPort: () => port() };
    const [project] = driverProjects({ recents: [{ id: "a", name: "crucible", root: "/work/crucible" }], hostOf: () => host, isDriver: () => false });
    expect(project!.open()).toBe(true);
    host = undefined;
    expect(project!.open()).toBe(false);
    await expect(project!.request("GET", "/x")).rejects.toThrow("crucible is not open");
  });

  it("only god mode's own folder gets the driver handler, and only while god mode is on", () => {
    const handle = vi.fn();
    expect(driverHandlerFor("/profile/driver/God mode")).toBeUndefined();
    enableGodMode({ isDriver: root => root === "/profile/driver/God mode", handle });
    expect(driverHandlerFor("/profile/driver/God mode")).toEqual({ handle });
    expect(driverHandlerFor("/work/crucible")).toBeUndefined();
  });
});

describe("god mode wiring: waking", () => {
  it("tells the app when it has started a project's backend, so the app stops treating it as paused", async () => {
    const woken = vi.fn(), live = port(false);
    const [project] = driverProjects({ recents: [{ id: "a", name: "crucible", root: "/work/crucible" }],
      hostOf: () => ({ driverPort: () => live }), isDriver: () => false, woken });
    await project!.wake();
    expect(live.wake).toHaveBeenCalledOnce();
    expect(woken).toHaveBeenCalledWith("a");
    live.wake.mockRejectedValueOnce(new Error("crucible could not be started."));
    await expect(project!.wake()).rejects.toThrow("could not be started");
    expect(woken).toHaveBeenCalledOnce();   // a failed wake reports nothing
  });
});
