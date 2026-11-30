export type Office = { id: string; name: string; timezone: string };
export type Range = { office_id: string; start: string; end: string };
export type Filters = Range & { status: string };
type Check = { id: string; label: string };
export type Work = {
  id: string;
  office_id: string;
  title: string;
  description?: string;
  assignee?: string;
  work_type: string;
  planned_day?: string;
  planned_at: string;
  due_at: string;
  status: string;
  version: number;
  overdue: boolean;
  due_soon: boolean;
  allowed_transitions?: string[];
  completion_checklist?: Check[];
};
export type HistoryEvent = {
  recorded_at: string;
  status: string;
  actor: string;
  note?: string;
  completion?: { checklist: Check[]; photo_url: string };
};
export type Template = {
  id: string;
  title: string;
  work_type: string;
  frequency: string;
  time_of_day: string;
  duration_minutes: number;
  active?: boolean;
};
export type Notice = {
  id: string;
  kind: string;
  title: string;
  assignee?: string;
  due_at: string;
  work_id: string;
  planned_day: string;
};

export class RequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Не удалось выполнить запрос.";

export async function request<T>(path: string, payload?: unknown): Promise<T> {
  const response = await fetch(path, payload === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new RequestError(data.error || data.detail || "Не удалось выполнить запрос.", response.status);
  return data as T;
}

export function formFields(form: HTMLFormElement) {
  const fields: Record<string, FormDataEntryValue> = {};
  new FormData(form).forEach((value, name) => { fields[name] = value; });
  return fields;
}

export const statusNames: Record<string, string> = {
  planned: "Запланировано", assigned: "Назначено", accepted: "Принято",
  in_progress: "В работе", completed: "Выполнено", verified: "Проверено",
  rejected: "Отклонено", cancelled: "Отменено",
};

export const workTypes: Record<string, string> = {
  cleaning: "Уборка", maintenance: "Техническое обслуживание", verification: "Поверка",
  repair: "Ремонт", inspection: "Осмотр", diagnosis: "Диагностика", modernization: "Модернизация",
};

export const frequencies: Record<string, string> = {
  weekly: "Каждую неделю", monthly: "Каждый месяц",
};

export function addDays(day: string, offset: number) {
  const date = new Date(day + "T12:00:00Z");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

export function periodDates(zone: string, period: number | "month") {
  const parts = new Intl.DateTimeFormat("en-US", {
    year: "numeric", month: "2-digit", day: "2-digit", timeZone: zone,
  }).formatToParts();
  const { year, month, day } = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  const today = [year, month, day].join("-");
  if (period !== "month") return { start: today, end: addDays(today, period) };
  const start = today.slice(0, 7) + "-01";
  const nextMonth = new Date(start + "T12:00:00Z");
  nextMonth.setUTCMonth(nextMonth.getUTCMonth() + 1);
  return { start, end: nextMonth.toISOString().slice(0, 10) };
}

export function localTime(iso: string, zone: string, date = false) {
  if (!iso) return "";
  return new Intl.DateTimeFormat("ru-RU", {
    ...(date ? { day: "numeric", month: "short" } : {}),
    hour: "2-digit", minute: "2-digit", timeZone: zone,
  }).format(new Date(iso));
}
