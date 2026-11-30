import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./copilot.css";

const topics = {
  auto: "Определить по вопросу",
  attention: "Риски по отделениям",
  anomaly: "Перерасход и аномалии",
  portfolio: "Портфель экономии",
  forecast: "Прогноз отказов",
  staffing: "Численность бригад",
  works: "История работ",
};
type Topic = keyof typeof topics;
type DialogueContext = {
  topic: Exclude<Topic, "auto">;
  parameters: Record<string, string | number>;
};
type Office = { id: string; name: string; code: string };
type Evidence = {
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
type Answer = {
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
  recommendations: {
    action: string;
    calculation_id: string;
    constraints: string[];
  }[];
  missing_data: string[];
  model_version: string;
  mode: "template" | "ollama";
  language_model?: string;
  history_id?: string;
};
type Exchange = { id: string; question: string; answer: Answer };

const examples: { question: string; topic: Topic }[] = [
  {
    question: "Какие пять отделений требуют внимания и почему?",
    topic: "attention",
  },
  { question: "Почему возник перерасход воды в ОПС 0015?", topic: "anomaly" },
  { question: "Что выбрать при бюджете 60 000 ₽?", topic: "portfolio" },
  {
    question: "Сколько нужно бригад при потоке 14 заявок в день?",
    topic: "staffing",
  },
];
const query = new URLSearchParams(location.search);
const decimal = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });

async function request<T>(
  path: string,
  signal: AbortSignal,
  payload?: object,
): Promise<T> {
  const response = await fetch(path, {
    signal,
    ...(payload
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }
      : {}),
  });
  const body = await response.json();
  if (!response.ok)
    throw new Error(body.error || "Не удалось получить данные.");
  return body as T;
}

function showValue(value: string | number | null) {
  if (value === null) return "Нет данных";
  if (typeof value === "number") return decimal.format(value);
  if (!/^-?\d+(?:\.\d+)?$/.test(value)) return value;
  const [whole, fraction] = value.split(".");
  return (
    whole.replace(/\B(?=(\d{3})+$)/g, " ") + (fraction ? `,${fraction}` : "")
  );
}

function showPeriod(period: Evidence["source"]["period"]) {
  const labels: Record<string, string> = {
    start: "с",
    end: "до",
    end_exclusive: "до (не включая)",
    timezone: "",
    as_of: "снимок",
    horizon_days: "горизонт, дней",
    horizon_months: "горизонт, месяцев",
  };
  return Object.entries(period)
    .map(([key, value]) =>
      [labels[key], String(value)].filter(Boolean).join(" "),
    )
    .join(" · ");
}

function Fact({ row }: { row: Evidence }) {
  return (
    <li className="copilot-fact">
      <div>
        <span>{row.label}</span>
        {row.office_id && <small>{row.office_id}</small>}
      </div>
      <strong>
        {showValue(row.value)}
        {row.unit ? ` ${row.unit}` : ""}
      </strong>
      <div className="copilot-source">
        <a href={row.source.href}>{row.source.label}</a>
        <small>
          {[
            showPeriod(row.source.period),
            row.source.dataset_id,
            row.source.version,
          ]
            .filter(Boolean)
            .join(" · ")}
        </small>
      </div>
    </li>
  );
}

function WorkDraft({ action, office, offices, listId }: {
  action: string;
  office: string;
  offices: Office[];
  listId: string;
}) {
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [link, setLink] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const creating = useRef(false);
  const requestId = useRef<string | null>(null);
  async function create() {
    if (creating.current || !form.current?.reportValidity()) return;
    creating.current = true;
    const data: Record<string, FormDataEntryValue> = {};
    new FormData(form.current).forEach((value, key) => {
      data[key] = value;
    });
    data.request_id = requestId.current ??= crypto.randomUUID();
    setBusy(true);
    setError("");
    try {
      const result = await request<{
        work: { id: string; office_id: string; planned_day: string };
      }>("/api/operations/create", new AbortController().signal, data);
      const params = new URLSearchParams({
        office_id: result.work.office_id,
        work_id: result.work.id,
        planned_day: result.work.planned_day,
      });
      setLink(`/operations?${params}`);
      setConfirming(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось создать работу.");
    } finally {
      creating.current = false;
      setBusy(false);
    }
  }
  if (link) return <p>Работа создана. <a href={link}>Открыть работу</a></p>;
  if (!editing) return <button type="button" className="button button-subtle" onClick={() => setEditing(true)}>Подготовить работу</button>;
  return (
    <section className="copilot-notes">
      <h4>Черновик работы</h4>
      <form ref={form} onChange={() => {
        requestId.current = null;
        setConfirming(false);
      }} onSubmit={(event) => {
        event.preventDefault();
        if (event.currentTarget.reportValidity()) setConfirming(true);
      }}>
        <div className="copilot-fields">
          <label className="field">Отделение
            <input name="office_id" list={listId} required defaultValue={office} readOnly={busy} />
            <datalist id={listId}>
              {offices.map((row) => <option key={row.id} value={row.id}>{row.code} · {row.name}</option>)}
            </datalist>
          </label>
          <label className="field">Вид работы
            <select name="work_type" defaultValue="diagnosis" disabled={busy}>
              <option value="diagnosis">Диагностика</option>
              <option value="inspection">Осмотр</option>
              <option value="maintenance">Обслуживание</option>
              <option value="repair">Ремонт</option>
              <option value="verification">Проверка</option>
              <option value="cleaning">Уборка</option>
              <option value="modernization">Модернизация</option>
            </select>
          </label>
          <label className="field">Название<input name="title" required maxLength={160} defaultValue={action.slice(0, 160)} readOnly={busy} /></label>
          <label className="field">Описание<input name="description" maxLength={400} defaultValue={action.slice(0, 400)} readOnly={busy} /></label>
          <label className="field">Начало<input name="planned_at" type="datetime-local" required readOnly={busy} /></label>
          <label className="field">Срок<input name="due_at" type="datetime-local" required readOnly={busy} /></label>
          <label className="field">Исполнитель<input name="assignee" maxLength={120} readOnly={busy} /></label>
        </div>
        {!confirming && <button className="button button-primary" type="submit">Проверить и продолжить</button>}
        {confirming && <div>
          <p>Подтвердите создание работы с указанными полями.</p>
          <button className="button button-primary" type="button" disabled={busy} onClick={() => void create()}>
            {busy ? "Создание…" : "Подтвердить создание"}
          </button>{" "}
          <button className="button button-subtle" type="button" disabled={busy} onClick={() => setConfirming(false)}>Изменить</button>
        </div>}
        {error && <p role="alert">{error}</p>}
      </form>
    </section>
  );
}

function AnswerCard({ entry, offices }: { entry: Exchange; offices: Office[] }) {
  const answer = entry.answer;
  const byId = new Map(answer.facts.map((row) => [row.evidence_id, row]));
  const highlights = answer.highlights.flatMap((id) => byId.get(id) ?? []);
  const rest = answer.facts.filter(
    (row) => !answer.highlights.includes(row.evidence_id),
  );
  const reference = (id: string) => {
    const fact = byId.get(id);
    return (
      fact && (
        <a key={id} href={fact.source.href}>
          {fact.label}
        </a>
      )
    );
  };
  return (
    <article
      className="card copilot-answer"
      aria-labelledby={`question-${entry.id}`}
    >
      <header>
        <h2 id={`question-${entry.id}`}>{entry.question}</h2>
        <p className="copilot-caption">
          {answer.topic ? topics[answer.topic] : "Уточнение"} ·{" "}
          {answer.model_version}
          {answer.mode === "ollama"
            ? ` · Модель ${answer.language_model}`
            : " · Ответ по данным"}
        </p>
      </header>
      <p>{answer.summary}</p>
      {highlights.length > 0 && (
        <ul className="copilot-facts">
          {highlights.map((row) => (
            <Fact key={row.evidence_id} row={row} />
          ))}
        </ul>
      )}
      {rest.length > 0 && (
        <details>
          <summary>Остальные факты ({rest.length})</summary>
          <ul className="copilot-facts">
            {rest.map((row) => (
              <Fact key={row.evidence_id} row={row} />
            ))}
          </ul>
        </details>
      )}
      {answer.facts.length > 0 && <details>
        <summary>Источники данных</summary>
        <ul>{answer.facts.map((fact) => <li key={fact.evidence_id}>
          <a href={fact.source.href}>{fact.source.label}</a> · {showPeriod(fact.source.period)} {fact.source.dataset_id} {fact.source.version}
        </li>)}</ul>
      </details>}
      {answer.facts.length > 0 && <details>
        <summary>Результаты расчётов</summary>
        <ul>{answer.facts.map((fact) => <li key={fact.evidence_id}>
          {fact.label}: {showValue(fact.value)} {fact.unit}
        </li>)}</ul>
      </details>}
      {answer.hypotheses.length > 0 && (
        <section className="copilot-notes">
          <h3>Что проверить</h3>
          <ul>
            {answer.hypotheses.map((hypothesis, index) => (
              <li key={index}>
                <p>{hypothesis.text}</p>
                <small>{hypothesis.limitations.join(" ")}</small>
                <div className="copilot-evidence">
                  {hypothesis.support.map(reference)}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      {answer.recommendations.length > 0 && (
        <section className="copilot-notes">
          <h3>Следующие действия</h3>
          <ul>
            {answer.recommendations.map((item, index) => (
              <li key={index}>
                <p>{item.action}</p>
                {item.constraints.length > 0 && (
                  <small>{item.constraints.join(" ")}</small>
                )}
                <div className="copilot-evidence">{reference(item.calculation_id)}</div>
                {window.peiCan("operations.create") && <WorkDraft
                  action={item.action}
                  office={byId.get(item.calculation_id)?.office_id || (answer.context?.parameters.office_id as string) || ""}
                  offices={offices}
                  listId={`work-offices-${entry.id}-${index}`}
                />}
              </li>
            ))}
          </ul>
        </section>
      )}
      {answer.missing_data.length > 0 && (
        <section className="copilot-notes">
          <h3>Каких данных не хватает</h3>
          <ul>
            {answer.missing_data.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}

function initialTopic(): Topic {
  const supplied = query.get("topic");
  return supplied && Object.hasOwn(topics, supplied)
    ? (supplied as Topic)
    : "auto";
}

function App() {
  const [question, setQuestion] = useState("");
  const [topic, setTopic] = useState<Topic>(initialTopic);
  const [officeId, setOfficeId] = useState(query.get("office_id") || "");
  const [officeSearch, setOfficeSearch] = useState("");
  const [offices, setOffices] = useState<Office[]>([]);
  const [officeStatus, setOfficeStatus] = useState("");
  const [officeDate, setOfficeDate] = useState(query.get("as_of") || "");
  const [start, setStart] = useState(query.get("start") || "");
  const [end, setEnd] = useState(query.get("end") || "");
  const [resource, setResource] = useState(query.get("resource") || "");
  const [budget, setBudget] = useState("");
  const [horizon, setHorizon] = useState("");
  const [arrival, setArrival] = useState("");
  const [entries, setEntries] = useState<Exchange[]>([]);
  const [lastContext, setLastContext] = useState<{
    question: string;
    context: DialogueContext;
  } | null>(null);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const pending = useRef<AbortController>();

  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ limit: "60", query: officeSearch });
      request<{ offices: Office[] }>(
        `/api/registry?${params}`,
        controller.signal,
      )
        .then((data) => {
          setOffices(data.offices);
          setOfficeStatus(
            !data.offices.length ? "По этому запросу отделений нет." : "",
          );
        })
        .catch((error) => {
          if (!controller.signal.aborted) setOfficeStatus(error.message);
        });
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [officeSearch]);
  useEffect(() => {
    const controller = new AbortController();
    request<{ entries: Exchange[] }>("/api/copilot/history", controller.signal).then(({ entries }) => {
      setEntries(entries);
      const latest = entries.find((entry) => entry.answer.context);
      if (latest?.answer.context) setLastContext({ question: latest.question, context: latest.answer.context });
    }).catch((error) => { if (!controller.signal.aborted) setStatus(error.message); })
      .finally(() => { if (!controller.signal.aborted) setHistoryLoading(false); });
    return () => controller.abort();
  }, []);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (lastContext) input.current?.focus();
  }, [lastContext]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = question.trim();
    if (!message || busy || historyLoading) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setStatus("Подбираем данные и рассчитываем ответ…");
    try {
      const answer = await request<Answer>(
        "/api/copilot/answer",
        controller.signal,
        {
          question: message,
          topic,
          ...(lastContext ? { context: lastContext.context } : {}),
          ...(officeId ? { office_id: officeId } : {}),
          ...(officeDate ? { as_of: officeDate } : {}),
          ...(start ? { start } : {}),
          ...(end ? { end } : {}),
          ...(resource ? { resource } : {}),
          ...(budget ? { budget_rub: budget } : {}),
          ...(horizon ? { horizon_months: Number(horizon) } : {}),
          ...(arrival ? { arrival_rate: Number(arrival) } : {}),
        },
      );
      if (pending.current !== controller) return;
      const entry = { id: answer.history_id!, question: message, answer };
      setEntries((current) => [entry, ...current].slice(0, 100));
      if (answer.context) {
        resetDraft();
        setLastContext({ question: message, context: answer.context });
      }
      setStatus("Ответ готов.");
    } catch (error) {
      if (pending.current === controller)
        setStatus(
          error instanceof Error ? error.message : "Не удалось получить ответ.",
        );
    } finally {
      if (pending.current === controller) {
        pending.current = undefined;
        setBusy(false);
      }
    }
  }

  function cancel() {
    pending.current?.abort();
    pending.current = undefined;
    setBusy(false);
    setStatus("Запрос отменён.");
  }

  function resetDraft() {
    setQuestion("");
    setTopic("auto");
    setOfficeId("");
    setOfficeSearch("");
    setOfficeDate("");
    setStart("");
    setEnd("");
    setResource("");
    setBudget("");
    setHorizon("");
    setArrival("");
  }

  return (
    <>
      <section className="page-header">
        <div>
          <h1>ИИ-помощник</h1>
          <p>
            Задайте вопрос о расходе, отказах оборудования, работах или
            экономии.
          </p>
        </div>
      </section>
      <form className="card copilot-form" onSubmit={submit}>
        {lastContext && (
          <div className="copilot-context">
            <div>
              <p>Контекст следующего вопроса</p>
              <p className="copilot-caption">
                {topics[lastContext.context.topic]} · {lastContext.question}
              </p>
            </div>
            <button
              className="button button-subtle"
              type="button"
              disabled={busy}
              onClick={() => {
                resetDraft();
                setLastContext(null);
                setStatus("");
                input.current?.focus();
              }}
            >
              Новый вопрос
            </button>
          </div>
        )}
        <label className="field">
          Вопрос
          <textarea
            ref={input}
            rows={3}
            maxLength={400}
            required
            disabled={busy}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <div className="copilot-examples" aria-label="Примеры вопросов">
          {examples.map((example) => (
            <button
              key={example.topic}
              className="button button-subtle"
              type="button"
              disabled={busy}
              onClick={() => {
                resetDraft();
                setLastContext(null);
                setStatus("");
                setTopic(example.topic);
                setQuestion(example.question);
                setStart(example.topic === "anomaly" ? "2026-08-03" : "");
                setEnd(example.topic === "anomaly" ? "2026-08-16" : "");
                input.current?.focus();
              }}
            >
              {example.question}
            </button>
          ))}
        </div>
        <div className="copilot-fields">
          <label className="field">
            Тема
            <select
              disabled={busy}
              value={topic}
              onChange={(event) => setTopic(event.target.value as Topic)}
            >
              {Object.entries(topics).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Поиск отделения
            <input
              disabled={busy}
              type="search"
              value={officeSearch}
              onChange={(event) => setOfficeSearch(event.target.value)}
              placeholder="По коду или названию"
            />
          </label>
          <label className="field">
            Отделение
            <select
              disabled={busy}
              value={officeId}
              onChange={(event) => setOfficeId(event.target.value)}
            >
              <option value="">Из вопроса или доступной области</option>
              {officeId &&
                !offices.some((office) => office.id === officeId) && (
                  <option value={officeId}>{officeId}</option>
                )}
              {offices.map((office) => (
                <option key={office.id} value={office.id}>
                  {office.code} · {office.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        {officeStatus && (
          <p className="copilot-caption" role="status">
            {officeStatus}
          </p>
        )}
        {topic !== "auto" && (
          <details>
            <summary>Параметры расчёта</summary>
            <div className="copilot-fields copilot-extra">
              {(topic === "attention" || topic === "forecast") && (
                <label className="field">
                  Дата снимка
                  <input
                    disabled={busy}
                    type="date"
                    value={officeDate}
                    onChange={(event) => setOfficeDate(event.target.value)}
                  />
                </label>
              )}
              {(topic === "anomaly" || topic === "works") && (
                <>
                  <label className="field">
                    Начало периода
                    <input
                      disabled={busy}
                      type="date"
                      value={start}
                      onChange={(event) => setStart(event.target.value)}
                    />
                  </label>
                  <label className="field">
                    Конец периода (не включается)
                    <input
                      disabled={busy}
                      type="date"
                      value={end}
                      onChange={(event) => setEnd(event.target.value)}
                    />
                  </label>
                </>
              )}
              {topic === "anomaly" && (
                <label className="field">
                  Ресурс
                  <select
                    disabled={busy}
                    value={resource}
                    onChange={(event) => setResource(event.target.value)}
                  >
                    <option value="">Из вопроса</option>
                    <option value="electricity">Электричество</option>
                    <option value="heat">Тепло</option>
                    <option value="water">Вода</option>
                    <option value="gas">Газ</option>
                  </select>
                </label>
              )}
              {topic === "portfolio" && (
                <>
                  <label className="field">
                    Бюджет, ₽
                    <input
                      disabled={busy}
                      type="number"
                      min="0"
                      max="1000000000"
                      step="0.01"
                      value={budget}
                      onChange={(event) => setBudget(event.target.value)}
                    />
                  </label>
                  <label className="field">
                    Горизонт, месяцев
                    <input
                      disabled={busy}
                      type="number"
                      min="1"
                      max="60"
                      value={horizon}
                      onChange={(event) => setHorizon(event.target.value)}
                    />
                  </label>
                </>
              )}
              {topic === "staffing" && (
                <label className="field">
                  Заявок за рабочий день
                  <input
                    disabled={busy}
                    type="number"
                    min="0.001"
                    max="1000"
                    step="any"
                    value={arrival}
                    onChange={(event) => setArrival(event.target.value)}
                  />
                </label>
              )}
            </div>
          </details>
        )}
        <div className="copilot-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={!question.trim() || busy || historyLoading}
          >
            {lastContext ? "Спросить с контекстом" : "Спросить"}
          </button>
          {busy && (
            <button
              className="button button-subtle"
              type="button"
              onClick={cancel}
            >
              Отменить
            </button>
          )}
          {entries.length > 0 && !busy && (
            <button
              className="button button-subtle"
              type="button"
              onClick={async () => {
                if (!window.confirm("Удалить сохранённую историю ответов? Это действие нельзя отменить.")) return;
                setBusy(true);
                try {
                  await request("/api/copilot/history/clear", new AbortController().signal, {});
                  setEntries([]);
                  setLastContext(null);
                  setStatus("История очищена.");
                } catch (error) {
                  setStatus(error instanceof Error ? error.message : "Не удалось очистить историю.");
                } finally {
                  setBusy(false);
                }
              }}
            >
              Очистить ответы
            </button>
          )}
          <p role="status">{status}</p>
        </div>
      </form>
      <div className="copilot-thread">
        {entries.map((entry) => (
          <AnswerCard key={entry.id} entry={entry} offices={offices} />
        ))}
      </div>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
