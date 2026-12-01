export type CalendarPreset = "month" | "quarter" | "year";
export type DateRange = { start: string; end: string };

export function displayCalendarDate(value: string | null | undefined) {
  return (value ?? "").replace(/^(\d{4})-(\d{2})-(\d{2})(T(?=\d{2}:)|(?=$|\s))/, (_, year, month, day, separator) =>
    `${day}.${month}.${year}${separator ? " " : ""}`,
  );
}

const dayMs = 86_400_000;

function isoDate(year: number, month: number, day = 1) {
  const date = new Date(0);
  date.setUTCFullYear(year, month, day);
  return date.toISOString().slice(0, 10);
}

export function officeCalendarDate(timeZone: string | undefined, now = new Date()) {
  const parts = new Intl.DateTimeFormat("en", { timeZone, year: "numeric", month: "numeric", day: "numeric" }).formatToParts(now);
  const find = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  return new Date(find("year"), find("month") - 1, find("day"));
}

export function previousCalendarPeriod(
  now: Date,
  preset: CalendarPreset,
): DateRange {
  const year = now.getFullYear();
  const month = now.getMonth();
  const months = preset === "year" ? 12 : preset === "quarter" ? 3 : 1;
  const boundary = month - (month % months);
  return {
    start: isoDate(year, boundary - months),
    end: isoDate(year, boundary),
  };
}

export function isCalendarDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000"))
    return false;
  const date = new Date(value);
  return (
    Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
  );
}

export function periodDays(start: string, end: string) {
  return (Date.parse(end) - Date.parse(start)) / dayMs;
}

export function calendarMonthContaining(date: string): DateRange {
  const [year, month] = date.split("-").map(Number);
  return { start: isoDate(year, month - 1), end: isoDate(year, month) };
}

export function previousYearPeriod({ start, end }: DateRange): DateRange {
  function shift(date: string) {
    const [year, month, day] = date.split("-").map(Number);
    const lastDay = Number(isoDate(year - 1, month, 0).slice(-2));
    return isoDate(year - 1, month - 1, Math.min(day, lastDay));
  }
  const range = { start: shift(start), end: shift(end) };
  return range.start < range.end
    ? range
    : {
        start: range.start,
        end: new Date(Date.parse(range.start) + dayMs).toISOString().slice(0, 10),
      };
}
