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
  loss_ranking: "Вклад отделений в перерасход",
  knowledge: "Методики и документация",
  incidents: "Срочные инциденты и стоимость задержки",
  modernization: "Эффект замены оборудования",
  weather: "Погода и градусо-дни",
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
  interrupted: "Генерация остановлена. Сохранена полученная часть ответа.",
  validation_partial: "Часть выводов не прошла проверку. Показаны доступные фрагменты.",
  no_evidence: "Для ответа с ИИ недостаточно проверенных данных.",
  busy: "Очередь языковой модели заполнена.",
  queue_timeout: "Истекло время ожидания модели в очереди.",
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
  partial?: boolean;
  chart?: string[];
  research_topics?: Topic[];
  related_questions?: string[];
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
  if (answer?.partial) return "ИИ · частичный ответ";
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

export async function research(
  payload: object,
  signal: AbortSignal,
  onProgress: (message: string) => void,
  onDelta: (text: string) => void,
): Promise<Answer> {
  const response = await fetch("/api/copilot/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify(payload),
    signal,
  });
  if (!response.ok) {
    const data = await response.json();
    throw new Error(data.error ?? "Не удалось начать исследование.");
  }
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader) throw new Error("Сервер не открыл поток ответа.");
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
        const event = frame.split("\n").find((line) => line.startsWith("event: "))?.slice(7);
        const data = frame.split("\n").find((line) => line.startsWith("data: "))?.slice(6);
        if (!data) continue;
        const result = JSON.parse(data);
        if (event === "status") onProgress(result.message);
        if (event === "tool_started") onProgress(result.label);
        if (event === "delta") onDelta(result.text);
        if (event === "error") throw new Error(result.error ?? "Исследование прервано.");
        if (event === "done") return result as Answer;
      }
    }
    throw new Error("Поток закрылся до завершения исследования.");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
