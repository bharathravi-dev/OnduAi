/** A calendar file for a meeting, made in the browser. It invites nobody: the person adds the guests. */

const stamp = (time: number) => new Date(time).toISOString().replace(/[-:]|\.\d{3}/g, "");
const plain = (text: string) => text.replace(/[\\;,]/g, "\\$&").replace(/\r?\n/g, "\\n");

export function meetingFile(id: string, company: string, topic: string, start: string, now = Date.now()): string {
  const from = Date.parse(start);
  return [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//OnduAI//EN",
    "BEGIN:VEVENT",
    `UID:${id}@onduai`,
    `DTSTAMP:${stamp(now)}`,
    `DTSTART:${stamp(from)}`,
    `DTEND:${stamp(from + 30 * 60_000)}`,
    `SUMMARY:${plain(`Meeting with ${company}`)}`,
    `DESCRIPTION:${plain(topic)}`,
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
}

export function download(name: string, type: string, text: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
