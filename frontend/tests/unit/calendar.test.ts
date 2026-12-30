import { expect, test } from "vitest";

import { meetingFile } from "../../src/calendar";

test("a meeting file holds the time in UTC, half an hour, and safe text", () => {
  const file = meetingFile("one", "Shops, Ltd; Co", "Line\nbreak", "2027-01-05T10:00:00+05:30", Date.UTC(2026, 11, 29));
  expect(file).toContain("DTSTART:20270105T043000Z\r\nDTEND:20270105T050000Z\r\n");
  expect(file).toContain("DTSTAMP:20261229T000000Z");
  expect(file).toContain("SUMMARY:Meeting with Shops\\, Ltd\\; Co");
  expect(file).toContain("DESCRIPTION:Line\\nbreak");
});
