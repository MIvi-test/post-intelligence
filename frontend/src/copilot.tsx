import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { CopilotAnswer } from "./copilot-answer";
import { CopilotModelSettings } from "./copilot-model-settings";
import { answerMode, request, research, resources, showPeriod, topics, type CopilotMode, type DialogueContext, type Exchange, type IncidentSignal, type Office, type Topic } from "./copilot-data";
import "./copilot.css";

const examples: { question: string; topic: Topic }[] = [
  {
    question: "Какие пять отделений требуют внимания и почему?",
    topic: "attention",
  },
  { question: "Почему выросли расходы?", topic: "anomaly" },
  { question: "Где выгоднее сэкономить при бюджете 60 000 ₽?", topic: "portfolio" },
  {
    question: "Сколько нужно бригад при потоке 14 заявок в день?",
    topic: "staffing",
  },
];
const query = new URLSearchParams(location.search);
function IncidentDraft({ signal, action }: { signal: IncidentSignal; action: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [incidentId, setIncidentId] = useState("");
  const sending = useRef(false);

  async function register(event: FormEvent) {
    event.preventDefault();
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError("");
    try {
      const result = await request<{ incident: { id: string } }>(
        "/api/incidents/register", new AbortController().signal, signal,
      );
      setIncidentId(result.incident.id);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Не удалось зарегистрировать инцидент.");
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  if (incidentId) {
    const params = new URLSearchParams({ id: incidentId, office_id: signal.office_id });
    return <p role="status">Сигнал связан с инцидентом <a href={`/incidents?${params}`}>Открыть инцидент</a></p>;
  }
  const diagnostic = new URLSearchParams({
    office_id: signal.office_id, resource: signal.resource, start: signal.start, end: signal.end,
  });
  return <details className="copilot-notes">
    <summary>Подготовить инцидент</summary>
    <form onSubmit={register}>
      <p>{signal.office_id} · {resources[signal.resource]} · {showPeriod({ start: signal.start, end_exclusive: signal.end })}</p>
      <p>{action}</p>
      <p><a href={`/anomalies?${diagnostic}`}>Проверить сигнал в диагностике</a></p>
      <button className="button button-primary" type="submit" disabled={busy}>
        {busy ? "Регистрация…" : "Подтвердить регистрацию"}
      </button>
      {error && <p role="alert">{error}</p>}
    </form>
  </details>;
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
    setBusy(true);
    setError("");
    try {
      data.request_id = requestId.current ??= Array.from(
        crypto.getRandomValues(new Uint8Array(16)),
        (byte) => byte.toString(16).padStart(2, "0"),
      ).join("");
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

function initialTopic(): Topic {
  const supplied = query.get("topic");
  return supplied && Object.hasOwn(topics, supplied)
    ? (supplied as Topic)
    : "auto";
}

function App() {
  const [question, setQuestion] = useState("");
  const [modelStatus, setModelStatus] = useState<{model: string | null; status: string}>();
  const [mode, setMode] = useState<CopilotMode>("ai");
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
  const [draftAnswer, setDraftAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [activeId, setActiveId] = useState<string>();
  const [historyQuery, setHistoryQuery] = useState("");
  const history = useRef<HTMLDialogElement>(null);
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

    }).catch((error) => { if (!controller.signal.aborted) setStatus(error.message); })
      .finally(() => { if (!controller.signal.aborted) setHistoryLoading(false); });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    request<{model: string | null; status: string}>("/api/copilot/model-status", controller.signal)
      .then(setModelStatus).catch(() => undefined);
    return () => controller.abort();
  }, []);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (activeId) document.getElementById(`reply-${activeId}-title`)?.focus();
  }, [activeId]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(question.trim(), {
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
    });
  }

  async function ask(message: string, parameters: object) {
    if (!message || pending.current || historyLoading) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setDraftAnswer("");
    setStatus(mode === "ai" ? "Подбираем данные для ответа с ИИ…" : "Подбираем данные и рассчитываем ответ…");
    try {
      const answer = await research(
        { ...parameters, question: message, mode },
        controller.signal,
        setStatus,
        (text) => setDraftAnswer((previous) => previous + text),
      );
      if (pending.current !== controller) return;
      const entry = { id: answer.history_id ?? crypto.randomUUID(), question: message, answer };
      setDraftAnswer("");
      setActiveId(entry.id);
      setEntries((current) => [entry, ...current].slice(0, 100));
      resetDraft();
      setLastContext(answer.context ? { question: message, context: answer.context } : null);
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

  const active = entries.find((entry) => entry.id === activeId);
  const titles = ["Какие ОПС требуют внимания?", "Почему выросли расходы?", "Где выгоднее сэкономить?", "Хватит ли ремонтных бригад?"];
  const descriptions = ["Найти отделения с риском отказа", "Объяснить отклонение от ожидаемого расхода", "Оценить меры и окупаемость", "Рассчитать очередь и загрузку"];
  function openEntry(entry: Exchange) {
    resetDraft();
    setStatus("");
    setLastContext(entry.answer.context ? { question: entry.question, context: entry.answer.context } : null);
    setActiveId(entry.id);
    history.current?.close();
  }

  async function clearHistory() {
    if (!window.confirm("Удалить сохранённую историю ответов?")) return;
    setBusy(true);
    try {
      await request("/api/copilot/history/clear", new AbortController().signal, {});
      setEntries([]);
      setActiveId(undefined);
      setLastContext(null);
      setStatus("История очищена.");
      history.current?.close();
    } catch (error) {
      setStatus((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <>
    <header className="copilot-toolbar">
      <div><strong>ИИ-ассистент</strong> <span className="copilot-muted">{active ? answerMode(active.answer) : mode === "ai" ? modelStatus?.model ? `ИИ · ${modelStatus.model}` : "С ИИ" : "По данным системы"}</span></div>
      <div className="copilot-inline-actions">
        <CopilotModelSettings />
        <button className="button button-subtle" type="button" onClick={() => history.current?.showModal()}>История</button>
        <button className="button button-subtle" type="button" disabled={busy} onClick={() => {
          resetDraft(); setLastContext(null); setActiveId(undefined); setStatus(""); input.current?.focus();
        }}>Новый диалог</button>
      </div>
    </header>
    <div className={`copilot-column ${active ? "copilot-conversation" : "copilot-start"}`}>
      {active ? <CopilotAnswer key={active.id} entry={active} offices={offices} busy={busy}
        onRepeat={() => void ask(active.question, {
          ...(active.answer.research_topics && active.answer.research_topics.length > 1
            ? {topic: "auto"} : {topic: active.answer.context?.topic ?? "auto"}),
          ...(active.answer.context ? {context: active.answer.context} : {}),
        })}
        onFollowUp={(next) => { setQuestion(next); input.current?.focus(); }}
        renderAction={(recommendation, office, index) => window.peiCan("operations.create")
          ? <>
            <WorkDraft action={recommendation.action} office={office} offices={offices} listId={`work-offices-${active.id}-${index}`} />
            {recommendation.incident_signal && <IncidentDraft signal={recommendation.incident_signal} action={recommendation.action} />}
          </>
          : index === 0 && <small>Создать работу может руководитель отделения или служба эксплуатации.</small>} />
      : <header className="copilot-hero">
        <h1>Что нужно выяснить сегодня?</h1>
        <p>Поиск и анализ данных почтовой сети</p>
      </header>}
      <form className="copilot-composer" onSubmit={submit} aria-busy={busy}>
        <label className="visually-hidden" htmlFor="copilot-question">Вопрос</label>
        <textarea id="copilot-question" ref={input} rows={2} maxLength={400} required disabled={busy}
          placeholder={active ? "Задайте уточняющий вопрос…" : "Спросите о расходах, отделениях или оборудовании…"}
          value={question} onChange={(event) => setQuestion(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              if (question.trim() && !busy && !historyLoading) event.currentTarget.form?.requestSubmit();
            }
          }} />
        <div className="copilot-inline-actions copilot-send">
          <label className="field copilot-response-mode">
            <span className="visually-hidden">Режим ответа</span>
            <select value={mode} disabled={busy} onChange={(event) => setMode(event.target.value as CopilotMode)}>
              <option value="system">Системный</option>
              <option value="ai">С ИИ</option>
            </select>
          </label>
      <details className="copilot-filters">
        <summary>Контекст{lastContext ? ` · ${topics[lastContext.context.topic]}` : ""}</summary>
        <div className="copilot-context-panel">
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
              placeholder="Код, название или адрес"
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
        {(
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
              {(topic === "auto" || topic === "anomaly" || topic === "works" || topic === "charges" || topic === "consumption" || topic === "loss_ranking" || topic === "weather") && (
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
              {(topic === "auto" || topic === "anomaly" || topic === "charges" || topic === "consumption" || topic === "loss_ranking") && (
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

        </div>
      </details>
          {busy ? <button className="button button-subtle" type="button" onClick={cancel}>Отменить</button>
            : <button className="button button-primary" type="submit" aria-label="Отправить" disabled={!question.trim() || historyLoading}><span aria-hidden="true">↑</span></button>}
        </div>
        <p className="copilot-muted">Ответы опираются на данные системы. Действия требуют подтверждения.</p>
      </form>
      {status && <p className="copilot-status" role="status">{status}</p>}
      {draftAnswer && <p className="copilot-summary-paragraph" aria-live="polite">
        {draftAnswer.replace(/\[\[[^\]]+\]\]/g, "")}
      </p>}

      {!active && <section className="copilot-prompts" aria-label="Популярные вопросы">
        <h2 className="copilot-small-heading">Популярные вопросы</h2>
        <div>{examples.map((example, index) => <button key={example.topic} type="button" disabled={busy} onClick={() => {
          resetDraft(); setLastContext(null); setStatus("Вопрос подставлен. Можно уточнить контекст и отправить."); setTopic(example.topic); setQuestion(example.question);
          input.current?.focus();
        }}><strong>{titles[index]}</strong><span>{descriptions[index]}</span></button>)}</div>
      </section>}
    </div>
    <dialog ref={history} className="copilot-history" aria-labelledby="copilot-history-title">
      <header className="copilot-toolbar"><h2 id="copilot-history-title">История</h2>
        <form method="dialog"><button className="button button-subtle">Закрыть</button></form>
      </header>
      <label className="field">Поиск по вопросам<input type="search" value={historyQuery} onChange={(event) => setHistoryQuery(event.target.value)} /></label>
      {historyLoading ? <p role="status">Загружаем историю…</p> : entries.length === 0 ? <p>История пока пуста.</p> : <>
        <ul>{entries.filter(({ question }) => question.toLocaleLowerCase("ru").includes(historyQuery.trim().toLocaleLowerCase("ru")))
          .map((entry) => <li key={entry.id}><button className="button button-subtle" disabled={busy} type="button" onClick={() => openEntry(entry)}>{entry.question}</button></li>)}</ul>
        {historyQuery.trim() && !entries.some(({ question }) => question.toLocaleLowerCase("ru").includes(historyQuery.trim().toLocaleLowerCase("ru"))) && <p>Вопросы не найдены.</p>}
        <button className="button button-subtle" disabled={busy} type="button" onClick={() => void clearHistory()}>Очистить историю</button>
      </>}
    </dialog>
  </>;
}

createRoot(document.getElementById("root")!).render(<App />);
