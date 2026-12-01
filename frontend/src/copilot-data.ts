export const topics = {
  auto: "Определить по вопросу",
  attention: "Риски по отделениям",
  anomaly: "Перерасход и аномалии",
  portfolio: "Портфель экономии",
  forecast: "Прогноз отказов",
  staffing: "Численность бригад",
  works: "История работ",
  passport: "Паспорт отделения",
  charges: "Начисления за ресурсы",
  consumption: "Сравнение потребления",
};

export const resources = {
  electricity: "Электричество",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
export type Topic = keyof typeof topics;
export type CopilotMode = "system" | "ai";
export type ModelProvider = "ollama" | "openai";

export const fallbackMessage = {
  not_configured: "Языковая модель не настроена.",
  no_evidence: "Для ответа с ИИ недостаточно проверенных данных.",
  busy: "Языковая модель обрабатывает другой запрос.",
  unauthorized: "Провайдер отклонил авторизацию.",
  not_found: "Модель или маршрут API отсутствует.",
  rate_limit: "Провайдер ограничил частоту запросов.",
  provider_error: "Провайдер вернул ошибку.",
  timeout: "Языковая модель не ответила вовремя.",
  unavailable: "Сервис языковой модели недоступен.",
  invalid_response: "Ответ модели не прошёл проверку формата и ссылок на факты.",
};
export type DialogueContext = {
  topic: Exclude<Topic, "auto">;
  parameters: Record<string, string | number>;
};
export type Office = { id: string; name: string; code: string; address_label?: string };
export type Evidence = {
  evidence_id: string;
  label: string;
  office_id: string | null;
  value: string | number | null;
  unit: string | null;
  source: {
    label: string;
    href: string;
    dataset_id: string | null;
    version: string | null;
    period: Record<string, string | number>;
  };
};
export type IncidentSignal = {
  office_id: string;
  resource: keyof typeof resources;
  start: string;
  end: string;
  source_mode: "daily";
  recommendation_id: string;
};
export type Recommendation = {
  action: string;
  calculation_id: string;
  constraints: string[];
  incident_signal?: IncidentSignal;
};
export type Answer = {
  topic: Exclude<Topic, "auto"> | null;
  context?: DialogueContext | null;
  summary: string;
  facts: Evidence[];
  highlights: string[];
  hypotheses: {
    text: string;
    support: string[];
    contradictions: string[];
    limitations: string[];
  }[];
  recommendations: Recommendation[];
  missing_data: string[];
  model_version: string;
  mode: "template" | ModelProvider;
  requested_mode?: CopilotMode;
  fallback_reason?: keyof typeof fallbackMessage;
  language_model?: string;
  history_id?: string;
};
export type Exchange = { id: string; question: string; answer: Answer };

const rounded = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const small = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });
const date = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC" });
const units: Record<string, string> = { kWh: "кВт·ч", m3: "м³", Gcal: "Гкал" };

export function showValue(value: Evidence["value"], unit: Evidence["unit"]) {
  if (value == null) return "Нет данных";
  if (typeof value === "string" && !/^-?\d+(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(value)) {
    return value;
  }
  const number = Number(value);
  const magnitude = Math.abs(number);
  const result = magnitude > 0 && magnitude < 0.0001
    ? (number < 0 ? "−" : "") + "< 0,0001"
    : (magnitude >= 0.01 ? rounded : small).format(number);
  return unit ? result + " " + (units[unit] ?? unit) : result;
}

function showDate(value: string | number) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)
    ? date.format(new Date(value))
    : String(value);
}

export function showPeriod(period: Evidence["source"]["period"]) {
  const labels: Record<string, string> = {
    start: "с", end: "по", end_exclusive: "до (не включая)", timezone: "",
    as_of: "снимок", horizon_days: "горизонт, дней", horizon_months: "горизонт, месяцев",
  };
  return Object.entries(period)
    .filter(([key]) => Object.hasOwn(labels, key))
    .map(([key, value]) => [labels[key], showDate(value)].filter(Boolean).join(" "))
    .join(" · ");
}

export function answerMode(answer?: Answer) {
  if (answer?.fallback_reason) return "Системный ответ · резервный режим";
  if (answer && answer.mode !== "template" && answer.language_model) return `ИИ · ${answer.language_model}`;
  return answer ? "Системный ответ" : "По данным системы";
}

export async function request<T>(path: string, signal: AbortSignal, payload?: object): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      signal,
      ...(payload ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("Нет связи с сервером. Проверьте подключение и повторите запрос.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok || body == null) {
    throw new Error(body?.error ?? (response.status === 403
      ? "У вас нет доступа к выбранным данным."
      : "Сервис временно недоступен. Повторите запрос."));
  }
  return body as T;
}
