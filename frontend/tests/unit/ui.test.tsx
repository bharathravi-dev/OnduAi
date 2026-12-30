import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { ApiError, call, query, session } from "../../src/api/client";
import { SourceLink, Status } from "../../src/components/ui";
import { duration, words } from "../../src/labels";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("only real web addresses become links, and they open safely", () => {
  render(
    <>
      <SourceLink title="Real" url="https://example.com/a" />
      <SourceLink title="Sample" url="https://bank.invalid/a" />
      <SourceLink title="Script" url="javascript:alert(1)" />
      <SourceLink title="File" url="upload" />
    </>,
  );
  const links = screen.getAllByRole("link");
  expect(links).toHaveLength(1);
  expect(links[0]?.getAttribute("rel")).toBe("noopener noreferrer");
  expect(links[0]?.getAttribute("href")).toBe("https://example.com/a");
});

test("a state is always written in words", () => {
  render(<Status code="STALE" />);
  expect(screen.getByText("Out of date")).toBeTruthy();
  expect(words("SOMETHING_NEW")).toBe("Something new");
});

test("empty filters are left out and values are escaped", () => {
  expect(query({ a: "", b: null, c: "x&y=1", d: 0 })).toBe("?c=x%26y%3D1&d=0");
  expect(query({ a: "" })).toBe("");
});

test("time taken", () => {
  expect(duration(null, null)).toBe("Not started");
  expect(duration("2026-01-01T00:00:00Z", "2026-01-01T00:02:05Z")).toBe("2 min 5 s");
});

test("an expired sign-in is removed, and the server's own message is shown", async () => {
  session.set("old");
  const error = { error: { code: "AUTH_REQUIRED", message: "Sign in again", traceId: "t" } };
  vi.stubGlobal("fetch", () => Promise.resolve(new Response(JSON.stringify(error), { status: 401 })));
  const failure = await call("/me").catch((e: unknown) => e);
  expect(failure).toBeInstanceOf(ApiError);
  expect((failure as ApiError).message).toBe("Sign in again");
  expect(session.token()).toBeNull();
});
