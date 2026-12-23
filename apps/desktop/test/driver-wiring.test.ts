import { afterEach, describe, expect, it, vi } from "vitest";
import { driverHandlerFor, driverProjects, enableGodMode, talkKeyPorts, voiceCardFor } from "../src/driver/wiring.js";

afterEach(() => enableGodMode(undefined));
const port = (running = true) => ({
  root: "/work/crucible", running: () => running,
  facts: vi.fn(async () => ({ setUp: true, role: "owner" as const, trusted: true })),
  wake: vi.fn(async () => {}), request: vi.fn(async () => ({ status: 200, body: {} })),
  processId: vi.fn(async () => "proc-1"), refreshed: vi.fn(),
});

describe("god mode wiring", () => {
  it("only god mode's own voice session is given the approval card", () => {
    const control = { cardShown: vi.fn(() => ({ id: "card-1", since: 5 })), reading: vi.fn(() => "approving" as const),
      hear: vi.fn(() => "approving" as const), speechBegan: vi.fn(),
      openCard: vi.fn(() => ({ id: "card-1", isBeingChanged: true })), listeningStarted: vi.fn(), listeningEnded: vi.fn() };
    expect(voiceCardFor("view", control)).toBeUndefined();
    expect(voiceCardFor(undefined, control)).toBeUndefined();
    expect(voiceCardFor("godMode", undefined)).toBeUndefined();
    const card = voiceCardFor("godMode", control)!;
    expect(card.shown()).toEqual({ id: "card-1", since: 5 });
    expect(card.reading("card-1", "send it")).toBe("approving");
    expect(control.hear).not.toHaveBeenCalled();
    card.hear("card-1", "send it"); card.speechBegan();
    expect(control.hear).toHaveBeenCalledExactlyOnceWith("card-1", "send it");
    expect(control.speechBegan).toHaveBeenCalledOnce();
    expect(card.open()).toEqual({ id: "card-1", isBeingChanged: true });
    card.listeningStarted();
    expect(control.listeningStarted).toHaveBeenCalledOnce(); expect(control.listeningEnded).not.toHaveBeenCalled();
    card.listeningEnded();
    expect(control.listeningEnded).toHaveBeenCalledOnce();
  });

  it("the talk key's press ends a countdown without waiting for the page; nothing else about it does", () => {
    const done: string[] = [], screenControl = { talkKeyDown: () => { done.push("countdown"); } };
    const ports = talkKeyPorts(() => ({ watchTalkKey: async () => {}, screenControl }), phase => { done.push(phase); });
    ports.post("down"); expect(done).toEqual(["countdown", "down"]);
    ports.post("up"); ports.post("cancelled"); expect(done).toEqual(["countdown", "down", "up", "cancelled"]);
    expect(() => { talkKeyPorts(() => undefined, () => {}).post("down"); }).not.toThrow();
  });

  it("nobody watches the talk key without god mode's project, so it is asked again", async () => {
    let host: { watchTalkKey(on: boolean): Promise<void>; screenControl: { talkKeyDown(): void } } | undefined;
    const { watch } = talkKeyPorts(() => host, () => {}), watchTalkKey = vi.fn(async (_on: boolean) => {});
    await expect(watch(true)).rejects.toThrow("God mode’s project is not open."); await expect(watch(false)).resolves.toBeUndefined();
    host = { watchTalkKey, screenControl: { talkKeyDown: () => {} } }; await watch(true); expect(watchTalkKey).toHaveBeenCalledExactlyOnceWith(true);
  });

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

  it("only god mode's own folder gets the driver handler, and only while god mode is on", async () => {
    const handle = vi.fn(async () => ({ ok: true as const, result: {} }));
    expect(driverHandlerFor("/profile/driver/God mode")).toBeUndefined();
    enableGodMode({ isDriver: root => root === "/profile/driver/God mode", handle });
    await driverHandlerFor("/profile/driver/God mode")!.handle("list_projects", { a: 1 });
    expect(handle).toHaveBeenCalledWith("list_projects", { a: 1 });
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

describe("god mode sees what its driver does", () => {
  it("reports each request and whether it worked, without changing the answer", async () => {
    const seen: unknown[] = [];
    enableGodMode({ isDriver: root => root === "/driver", observe: (op, args, ok) => { seen.push([op, args, ok]); },
      handle: async op => op === "stop_chat" ? { ok: false, error: "no" } : { ok: true, result: { done: true } } });
    const handler = driverHandlerFor("/driver")!;
    expect(await handler.handle("send_to_chat", { project: "p1" })).toEqual({ ok: true, result: { done: true } });
    expect(await handler.handle("stop_chat", { project: "p2" })).toEqual({ ok: false, error: "no" });
    expect(seen).toEqual([["send_to_chat", { project: "p1" }, true], ["stop_chat", { project: "p2" }, false]]);
  });
  it("an observer that throws never costs the driver its answer", async () => {
    enableGodMode({ isDriver: () => true, observe: () => { throw new Error("boom"); }, handle: async () => ({ ok: true, result: {} }) });
    expect(await driverHandlerFor("/driver")!.handle("list_projects", {})).toEqual({ ok: true, result: {} });
  });
});
