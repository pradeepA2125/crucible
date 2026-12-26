import { describe, expect, it } from "vitest";
import type { FeedThread, ProjectFeed } from "../../../../desktop/src/god-mode-protocol";
import { discussedProject, formatElapsed, projectTile } from "./tiles";

const NOW = Date.parse("2026-11-15T10:00:00Z");
const thread = (patch: Partial<FeedThread>): FeedThread => ({
  threadId: "t1", title: "Hero scene rewrite", turnActive: false, pendingGates: 0, gateKinds: [],
  turnStartedAt: null, doing: "", lastTurn: null, updatedAt: "2026-11-15T09:00:00Z", driven: false, ...patch,
});
const feed = (patch: Partial<ProjectFeed>): ProjectFeed => ({
  id: "p1", name: "pradeep-site", paused: false, readOnly: "", threads: [], ...patch,
});
const ended = (outcome: NonNullable<FeedThread["lastTurn"]>["outcome"], endedAt: string) => ({ outcome, endedAt, turnKind: "user" as const });

describe("projectTile", () => {
  it("needs you wins over a running chat", () => {
    const tile = projectTile(feed({ threads: [
      thread({ threadId: "run", turnActive: true, turnStartedAt: "2026-11-15T09:59:00Z" }),
      thread({ threadId: "gate", pendingGates: 1, gateKinds: ["command"] }),
    ] }), NOW);
    expect(tile).toMatchObject({ id: "p1", name: "pradeep-site", state: "needs", label: "Needs you",
      line: "Waiting on a command card" });
  });

  it.each([
    ["edit", "Waiting on an edit card"], ["mcp_tool", "Waiting on a tool card"], ["clarify", "Waiting on a question"],
    ["mode", "Waiting on a plan choice"], ["team_plan", "Waiting on a team plan"], ["something_new", "Waiting on a card"],
  ])("words a %s card", (kind, line) => {
    expect(projectTile(feed({ threads: [thread({ pendingGates: 1, gateKinds: [kind] })] }), NOW).line).toBe(line);
  });

  it("working shows elapsed and what it is doing", () => {
    const tile = projectTile(feed({ threads: [thread({ threadId: "run", turnActive: true,
      turnStartedAt: new Date(NOW - 125_000).toISOString(), doing: "Running tests" })] }), NOW);
    expect(tile).toMatchObject({ state: "working", label: "Working · 2m", line: "Running tests" });
  });

  it("working falls back to the chat title when nothing is described", () => {
    const tile = projectTile(feed({ threads: [thread({ turnActive: true,
      turnStartedAt: new Date(NOW - 5_000).toISOString(), title: "Voice latency fix" })] }), NOW);
    expect(tile.line).toBe("Voice latency fix");
    expect(tile.label).toBe("Working · 5s");
  });

  it("done comes from the newest finished turn", () => {
    const tile = projectTile(feed({ threads: [
      thread({ threadId: "old", title: "Old failure", lastTurn: ended("failed", "2026-11-15T08:00:00Z") }),
      thread({ threadId: "new", title: "Hero scene rewrite", lastTurn: ended("completed", "2026-11-15T09:30:00Z") }),
    ] }), NOW);
    expect(tile).toMatchObject({ state: "done", label: "Done", line: "Hero scene rewrite" });
  });

  it.each(["failed", "provider_stopped"] as const)("%s reads as failed", outcome => {
    const tile = projectTile(feed({ threads: [thread({ lastTurn: ended(outcome, "2026-11-15T09:30:00Z") })] }), NOW);
    expect(tile).toMatchObject({ state: "failed", label: "Failed" });
  });

  it("a turn the user stopped reads as stopped, not failed", () => {
    const tile = projectTile(feed({ threads: [thread({ lastTurn: ended("stopped", "2026-11-15T09:30:00Z") })] }), NOW);
    expect(tile).toMatchObject({ state: "idle", label: "Stopped" });
  });

  it("a project with no chats says so", () => {
    expect(projectTile(feed({ threads: [] }), NOW)).toMatchObject({ state: "empty", label: "", line: "No chats yet" });
  });

  it("a paused project never seen is not guessed at", () => {
    expect(projectTile(feed({ paused: true, threads: null }), NOW)).toMatchObject({ state: "paused", label: "Paused", line: "Not checked yet" });
  });

  it("a paused project keeps its last recorded state", () => {
    const tile = projectTile(feed({ paused: true, threads: [thread({ lastTurn: ended("completed", "2026-11-15T09:30:00Z") })] }), NOW);
    expect(tile.state).toBe("done");
  });

  it("a read-only reason replaces the line only when nothing else is happening", () => {
    const reason = "beta is not trusted yet; open it and trust it first.";
    expect(projectTile(feed({ readOnly: reason, threads: [] }), NOW)).toMatchObject({ state: "empty", line: reason });
    expect(projectTile(feed({ readOnly: reason, threads: [thread({ lastTurn: ended("stopped", "2026-11-15T09:30:00Z") })] }), NOW).line).toBe(reason);
    expect(projectTile(feed({ readOnly: reason, threads: [thread({ pendingGates: 1, gateKinds: ["command"] })] }), NOW).line)
      .toBe("Waiting on a command card");
  });
});

describe("formatElapsed", () => {
  it.each([[45_000, "45s"], [125_000, "2m"], [3_900_000, "1h 5m"], [3_600_000, "1h"], [-5, "0s"]])("%d ms", (ms, text) => {
    expect(formatElapsed(ms)).toBe(text);
  });
});

describe("discussedProject", () => {
  const projects = [{ id: "a", name: "pradeep-site" }, { id: "b", name: "crucible" }];
  it("finds the project named in the line", () => {
    expect(discussedProject("In pradeep-site, the hero scene rewrite is finished.", projects, null)).toBe("a");
  });
  it("ignores case", () => { expect(discussedProject("Crucible is still working.", projects, null)).toBe("b"); });
  it("matches whole words only", () => { expect(discussedProject("Many crucibles later.", projects, "a")).toBe("a"); });
  it("falls back when nothing is named", () => { expect(discussedProject("Sent.", projects, "b")).toBe("b"); });
  it("takes the first project named", () => {
    expect(discussedProject("crucible first, then pradeep-site", projects, null)).toBe("b");
  });
});
