import { afterEach, expect, test, vi } from "vitest";

import { type Connection, EventParser, follow, type RunEvent } from "../../src/api/stream";

const line = (seq: number, type = "PROGRESS") => `id: ${seq}\nevent: ${type}\ndata: {"message":"m${seq}"}\n\n`;
const reply = (...parts: string[]) =>
  new Response(
    new ReadableStream({
      start(control) {
        parts.forEach((part) => control.enqueue(new TextEncoder().encode(part)));
        control.close();
      },
    }),
  );

afterEach(() => vi.unstubAllGlobals());

test("events survive being cut anywhere, and heartbeats are skipped", () => {
  const text = `${line(1)}: still running\n\n${line(2)}`;
  for (let cut = 0; cut <= text.length; cut++) {
    const parser = new EventParser();
    const events = [...parser.push(text.slice(0, cut)), ...parser.push(text.slice(cut))];
    expect(events.map((e) => e.seq)).toEqual([1, 2]);
  }
});

async function run(answers: (() => Response | Promise<Response>)[]) {
  const asked: (string | null)[] = [];
  vi.stubGlobal("fetch", (_url: string, options: { headers: Headers }) => {
    asked.push(options.headers.get("Last-Event-ID"));
    return Promise.resolve().then(answers[asked.length - 1] ?? (() => Promise.reject(new Error("asked too often"))));
  });
  const events: RunEvent[] = [];
  const states: Connection[] = [];
  await follow("/x", new AbortController().signal, (e) => events.push(...e), (s) => states.push(s), 1);
  return { asked, seen: events.map((e) => e.seq), last: states.at(-1), states };
}

test("a lost connection continues after the last event and drops repeats", async () => {
  const result = await run([
    () => reply(line(1), line(2), "id: 3\nda"),
    () => Promise.reject(new TypeError("offline")),
    () => new Response("busy", { status: 503 }),
    () => reply(line(2), line(3), line(4, "RUN_FINISHED")),
  ]);
  expect(result.asked).toEqual(["0", "2", "2", "2"]);
  expect(result.seen).toEqual([1, 2, 3, 4]);
  expect(result.states).toContain("reconnecting");
  expect(result.last).toBe("ended");
});

test("a refusal is not repeated", async () => {
  const result = await run([() => new Response("{}", { status: 404 })]);
  expect(result.asked).toHaveLength(1);
  expect(result.last).toBe("failed");
});
