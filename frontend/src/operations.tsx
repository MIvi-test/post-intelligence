import { type FormEvent, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  type Filters, type Notice, type Office, type Range, type Template, type Work,
  RequestError, addDays, formFields, frequencies, localTime, messageOf, periodDates, request, statusNames, workTypes,
} from "./operations-api";
import { Badge, WorkCard, type Mutation } from "./operations-work";
import { useRegistryLabels } from "./registry-labels";
import { SearchableSelect } from "./entity-search";

const moscow = "Europe/Moscow";
const initialFilters: Filters = { office_id: "", status: "", ...periodDates(moscow, 7) };
const query = new URLSearchParams(location.search);
const linkedOffice = query.get("office_id");
const linkedWork = query.get("work_id");
const linkedDay = query.get("planned_day") ?? "";
const recommendation = query.get("recommendation");
const portfolioTitle = query.get("portfolio_title")?.trim();
const portfolioContext = query.get("portfolio_context")?.trim();
const dateHeading = new Intl.DateTimeFormat("ru-RU", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

type Calendar = { works: Work[]; templates: Template[]; zone: string; status: string; start: string; end: string };
type FocusTarget = { id: string; open?: boolean };
type Editor = { start: string; recommendation?: string; portfolioTitle?: string; portfolioContext?: string };

function WorkType({ initial = "cleaning", labels }: { initial?: string; labels: Record<string, string> }) {
  return <label className="field">Вид работы<select name="work_type" defaultValue={initial} required>
    {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
  </select></label>;
}

function WorkEditor({ editor, office, mutate, close, labels }: { labels: Record<string, string>; editor: Editor; office: string; mutate: Mutation; close: () => void }) {
  const title = useRef<HTMLHeadingElement>(null);
  const requestId = useRef<string>();
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { title.current?.focus(); }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    requestId.current ??= crypto.randomUUID();
    const payload = { ...formFields(event.currentTarget), office_id: office, request_id: requestId.current };
    setBusy(true);
    try {
      await mutate("/api/operations/create", payload, () => "Работа создана.", close);
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return <section className="card operations-section" aria-labelledby="editor-title" id="work-editor">
    <h2 ref={title} id="editor-title" tabIndex={-1}>Новая работа</h2>
    <form id="work-form" onSubmit={(event) => void submit(event)}>
      <fieldset disabled={busy} className="operations-editor-fields">
      <div className="operations-form-grid">
        <WorkType labels={labels} initial={editor.portfolioTitle ? "modernization" : editor.recommendation ? "diagnosis" : "cleaning"} />
        <label className="field">Название<input name="title" maxLength={160} required defaultValue={editor.portfolioTitle ?? (editor.recommendation ? "Проверить ночную нагрузку" : "")} /></label>
        <label className="field">Начало<input name="planned_at" type="datetime-local" required defaultValue={editor.start + "T09:00"} /></label>
        <label className="field">Срок выполнения<input name="due_at" type="datetime-local" required defaultValue={editor.start + "T10:00"} /></label>
        <label className="field">Исполнитель<input name="assignee" maxLength={120} /></label>
        <label className="field">Описание<input name="description" maxLength={400} defaultValue={editor.portfolioContext ?? (editor.recommendation ? `Рекомендация: ${editor.recommendation}` : "")} /></label>
      </div>
      <div className="operations-actions">
        <button className="button button-subtle" id="cancel-work" type="button" onClick={close}>Отмена</button>
        <button className="button button-primary" disabled={busy}>Сохранить работу</button>
      </div>
      </fieldset>
    </form>
  </section>;
}

type GenerationPreview = {
  token: string;
  count: number;
  works: { title: string; planned_day: string; planned_at: string; due_at: string; template_id: string }[];
};

function Templates({ templates, placeholder, office, start, end, zone, mutate, generate, labels }: {
  labels: Record<string, string>;
  templates: Template[];
  placeholder: string;
  office: string;
  start: string;
  mutate: Mutation;
  end: string;
  zone: string;
  generate: (token: string) => Promise<void>;
}) {
  const details = useRef<HTMLDetailsElement>(null);
  const [saving, setSaving] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [plan, setPlan] = useState<GenerationPreview>();
  const [previewError, setPreviewError] = useState("");
  const canTemplate = !!office && window.peiCan("operations.template");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = formFields(form);
    setSaving(true);
    try {
      await mutate("/api/operations/template", { ...fields, office_id: office, duration_minutes: Number(fields.duration_minutes) },
        () => "Шаблон сохранён.", () => {
          form.reset();
          if (details.current) details.current.open = false;
        });
    } finally {
      setSaving(false);
    }
  }

  async function review() {
    setGenerating(true);
    setPreviewError("");
    setPlan(undefined);
    try {
      setPlan(await request<GenerationPreview>("/api/operations/generate/preview", { office_id: office, start, end }));
    } catch (error) {
      setPreviewError(messageOf(error));
    } finally {
      setGenerating(false);
    }
  }

  async function generateWorks() {
    if (!plan?.count) return;
    setGenerating(true);
    try { await generate(plan.token); } finally { setGenerating(false); setPlan(undefined); }
  }

  return <section className="card operations-section operations-templates" aria-labelledby="templates-title">
    <header className="operations-heading"><h2 id="templates-title">Повторяющиеся работы</h2></header>
    {!templates.length && <p id="templates-empty" className="operations-hint">{placeholder}</p>}
    <ul id="templates-list" className="operations-template-list">{templates.map((template) => <li key={template.id}>
      <strong>{template.title}</strong>
      <p className="operations-hint">{[
        labels[template.work_type] || template.work_type,
        frequencies[template.frequency] || template.frequency,
        template.time_of_day.slice(0, 5),
        `${template.duration_minutes} мин`,
      ].join(" · ")}</p>
    </li>)}</ul>
    <button id="generate-works" className="button button-subtle operations-generate" type="button"
      disabled={!canTemplate || generating || !templates.some((item) => item.active !== false)} onClick={() => void review()}>
      Проверить работы за выбранный период
    </button>
    {previewError && <p role="alert">{previewError}</p>}
    {plan && <section aria-label="Предпросмотр повторяющихся работ">
      <p role="status">{plan.count ? `Будет создано работ: ${plan.count}.` : "За выбранный период новых работ нет."}</p>
      {plan.count > 0 && <>
        <ul>{plan.works.map(work => <li key={work.template_id + "/" + work.planned_day}>
          {work.title} · {localTime(work.planned_at, zone, true)} — {localTime(work.due_at, zone, true)}
        </li>)}</ul>
        <button type="button" className="button button-primary" disabled={generating} onClick={() => void generateWorks()}>Подтвердить создание</button>{" "}
      </>}
      <button type="button" className="button button-subtle" disabled={generating} onClick={() => setPlan(undefined)}>Закрыть список</button>
    </section>}
    {canTemplate && <details ref={details} className="operations-add-template">
      <summary>Добавить шаблон</summary>
      <form id="template-form" onSubmit={(event) => void submit(event)}>
        <WorkType labels={labels} />
        <label className="field">Название<input name="title" maxLength={160} required /></label>
        <div className="operations-form-grid">
          <label className="field">Первая дата<input name="starts_on" type="date" defaultValue={start} required /></label>
          <label className="field">Периодичность<select name="frequency">
            {Object.entries(frequencies).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></label>
          <label className="field">Время начала<input name="time_of_day" type="time" defaultValue="09:00" required /></label>
          <label className="field">Длительность, мин<input name="duration_minutes" type="number" defaultValue="60" min={1} max={10080} step={1} required /></label>
        </div>
        <label className="field">Исполнитель<input name="assignee" maxLength={120} /></label>
        <button className="button button-primary" disabled={saving}>Сохранить шаблон</button>
      </form>
    </details>}
  </section>;
}

function Inbox({ notices, zone, error, openWork, markRead }: {
  notices: Notice[];
  zone: string;
  error: string;
  openWork: (notice: Notice) => void;
  markRead: (id: string) => Promise<void>;
}) {
  const [reading, setReading] = useState<string[]>([]);
  async function read(id: string) {
    setReading((ids) => [...ids, id]);
    try { await markRead(id); } finally { setReading((ids) => ids.filter((item) => item !== id)); }
  }

  return <section className="card operations-section operations-inbox" aria-labelledby="inbox-title" id="work-inbox">
    <header className="operations-heading">
      <h2 id="inbox-title">Уведомления о сроках</h2>
      <span id="work-inbox-count" className="operations-hint" role="status">
        {notices.length === 50 ? "Первые 50 непрочитанных" : !!notices.length && `Непрочитанных: ${notices.length}`}
      </span>
    </header>
    <p id="work-inbox-message" className="operations-hint" role="status">
      {error || (!notices.length && "Нет непрочитанных уведомлений.")}
    </p>
    <ul id="work-inbox-list" className="operations-template-list">{notices.map((notice) => {
      const overdue = notice.kind === "escalation";
      return <li key={notice.id}>
        <Badge tone={overdue ? "late" : "soon"}>{overdue ? "Эскалация просрочки" : "Срок в течение суток"}</Badge>
        <p>{notice.title}</p>
        <p className="operations-hint">Срок {localTime(notice.due_at, zone, true)} · {notice.assignee || "Исполнитель не назначен"}</p>
        <div className="operations-actions">
          <button className="button button-subtle" type="button" onClick={() => openWork(notice)}>К работе</button>
          <button className="button button-subtle" type="button" disabled={reading.includes(notice.id)} onClick={() => void read(notice.id)}>Отметить прочитанным</button>
        </div>
      </li>;
    })}</ul>
  </section>;
}

type WorkView = "calendar" | "list" | "templates" | "acceptance" | "effect";

function WorkListing({ calendar, busy, placeholder, mutate, onComplete, view, offices, labels }: {
  labels: Record<string, string>;
  calendar?: Calendar;
  busy: boolean;
  placeholder: string;
  mutate: Mutation;
  onComplete: (id: string) => Promise<void>;
  view: WorkView;
  offices: Office[];
}) {
  const works = calendar?.works ?? [];
  const status = calendar?.status;
  const overdue = works.filter((work) => work.overdue).length;
  const soon = works.filter((work) => work.due_soon).length;
  const filtered = status === "overdue" || status === "due_soon" ? works.filter((work) => work[status]) : works;
  const displayed = filtered.filter((work) => view === "acceptance" ? work.status === "completed" : view === "effect" ? work.status === "verified" : true);
  const grouped = new Map<string, Work[]>();
  for (const work of displayed) {
    const day = work.planned_day || work.planned_at.slice(0, 10);
    const items = grouped.get(day) ?? [];
    items.push(work);
    grouped.set(day, items);
  }
  const days = calendar ? Math.round((Date.parse(calendar.end) - Date.parse(calendar.start)) / 86400000) : 0;
  const gridDays = days > 0 && days <= 42 && calendar
    ? Array.from({ length: days }, (_, index) => addDays(calendar.start, index)) : [];
  const offset = gridDays.length ? (new Date(gridDays[0] + "T12:00:00Z").getUTCDay() + 6) % 7 : 0;

  return <section className="card operations-section operations-listing" aria-labelledby="work-title">
    <header className="operations-heading">
      <h2 id="work-title">{view === "acceptance" ? "Ожидают приёмки" : view === "effect" ? "Проверка эффекта" : "Работы за период"}</h2>
      <span id="work-count" className="operations-hint">{calendar && `Всего: ${displayed.length}`}</span>
    </header>
    {view === "effect" && <p className="operations-hint">Показаны принятые работы. Откройте подтверждение экономии в карточке; наличие работы само по себе не подтверждает эффект.</p>}
    {view === "calendar" && calendar && (gridDays.length ? <div className="operations-calendar-wrap">
      <div className="operations-calendar" aria-label="Работы по дням">
        {["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map(day => <strong key={day}>{day}</strong>)}
        {Array.from({ length: offset }, (_, index) => <span key={`empty-${index}`} aria-hidden="true" />)}
        {gridDays.map(day => <div className="operations-calendar-day" key={day}>
          <span>{dateHeading.format(new Date(day + "T12:00:00Z"))}</span>
          {grouped.has(day) ? <a href={`#work-day-${day}`}>Работ: {grouped.get(day)!.length}</a> : <small>Нет работ</small>}
        </div>)}
      </div>
    </div> : <p className="operations-hint">Для календарной сетки выберите период не более 42 дней. Ниже показан список работ.</p>)}
    {!!(overdue || soon) && <div id="work-deadlines" className="operations-deadlines">
      {!!overdue && <Badge tone="late">Просрочено: {overdue}</Badge>}
      {!!soon && <Badge tone="soon">Срок в течение суток: {soon}</Badge>}
    </div>}
    {!displayed.length && <p id="work-empty" className="operations-hint">{calendar
      ? status ? "Нет работ, соответствующих фильтру." : "Нет запланированных работ за этот период."
      : placeholder}</p>}
    <div id="work-days" aria-busy={busy}>{Array.from(grouped).sort(([a], [b]) => a.localeCompare(b)).map(([day, items]) =>
      <section className="operations-day" id={`work-day-${day}`} key={day}>
        <h3>{dateHeading.format(new Date(day + "T12:00:00Z"))}</h3>
        {items.map((work) => <div key={`${work.id}:${work.version}`}><p className="operations-hint">{offices.find((office) => office.id === work.office_id)?.name ?? work.office_id}</p><WorkCard labels={labels} work={work} zone={offices.find((office) => office.id === work.office_id)?.timezone ?? calendar?.zone ?? moscow} mutate={mutate} onComplete={onComplete} /></div>)}
      </section>)}</div>
  </section>;
}

function Operations() {
  const labels = useRegistryLabels("work_types", workTypes);
  const [offices, setOffices] = useState<Office[]>();
  const [filters, setFilters] = useState(initialFilters);
  const filterValue = useRef(initialFilters);
  const [calendar, setCalendar] = useState<Calendar>();
  const [inbox, setInbox] = useState<{ notices: Notice[]; error: string }>();
  const [loading, setLoading] = useState(false);
  const [initialError, setInitialError] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean }>();
  const [editor, setEditor] = useState<Editor>();
  const [focus, setFocus] = useState<FocusTarget>();
  const [view, setView] = useState<WorkView>("calendar");
  const [demoPeriod, setDemoPeriod] = useState<{ start: string; end: string }>();
  const newWork = useRef<HTMLButtonElement>(null);
  const nextCalendar = useRef(0);
  const nextInbox = useRef(0);
  const { office_id, status, start, end } = filters;
  const office = offices?.find((item) => item.id === office_id);
  const zone = calendar?.zone ?? office?.timezone ?? moscow;

  function change(next: Filters) {
    filterValue.current = next;
    setFilters(next);
  }

  function report(text: string, error = false) {
    setMessage({ text, error });
  }

  function valid(range: Range) {
    if (!range.start || !range.end) {
      report("Укажите начальную и конечную даты.", true);
      return false;
    }
    if (range.start >= range.end) {
      report("Конечная дата не может быть раньше начальной.", true);
      return false;
    }
    return true;
  }

  async function loadInbox(officeId: string) {
    if (!officeId) return;
    const version = ++nextInbox.current;
    const current = () => version === nextInbox.current && filterValue.current.office_id === officeId;
    try {
      const { notifications } = await request<{ notifications: Notice[] }>(`/api/operations/notifications?${new URLSearchParams({ office_id: officeId })}`);
      if (current()) setInbox({ notices: notifications, error: "" });
    } catch (error) {
      if (current()) setInbox((previous) => ({ notices: previous?.notices ?? [], error: messageOf(error) }));
    }
  }

  async function refresh(selection: Filters, officeZone?: string, target?: FocusTarget) {
    if (!valid(selection)) return;
    const version = ++nextCalendar.current;
    const { office_id, start, end, status } = selection;
    const params = new URLSearchParams({ office_id, start, end });
    if (Object.hasOwn(statusNames, status)) params.set("status", status);
    setLoading(true);
    try {
      const [work, recurring] = await Promise.all([
        request<{ works: Work[]; timezone?: string }>(`/api/operations?${params}`),
        office_id ? request<{ templates: Template[] }>(`/api/operations/templates?${new URLSearchParams({ office_id })}`) : Promise.resolve({ templates: [] }),
      ]);
      if (version !== nextCalendar.current) return;
      setCalendar({ works: work.works, templates: recurring.templates, zone: work.timezone || officeZone || moscow, status, start, end });
      setFocus(target);
      await loadInbox(office_id);
    } catch (error) {
      if (version === nextCalendar.current) throw error;
    } finally {
      if (version === nextCalendar.current) setLoading(false);
    }
  }

  useEffect(() => {
    async function initialize() {
      await window.peiSession;
      const { offices } = await request<{ offices: Office[] }>("/api/operations/offices");
      setOffices(offices);
      try {
        const options = await request<{ date_max: string }>("/api/demo/simulation/office/options");
        const last = new Date(options.date_max + "T00:00:00Z");
        const quarter = new Date(Date.UTC(last.getUTCFullYear(), Math.floor(last.getUTCMonth() / 3) * 3, 1));
        setDemoPeriod({ start: quarter.toISOString().slice(0, 10), end: addDays(options.date_max, 1) });
      } catch { /* The calendar remains usable without the archive preset. */ }
      const selected = offices.find((item) => item.id === linkedOffice);
      if (!offices.length) return;
      const linked = !!selected && linkedOffice === selected.id && linkedWork && /^\d{4}-\d{2}-\d{2}$/.test(linkedDay)
        && Number.isFinite(new Date(linkedDay + "T12:00:00Z").getTime());
      const params = new URLSearchParams(location.search);
      const start = params.get("start");
      const end = params.get("end");
      const requestedDays = start && end ? (Date.parse(end) - Date.parse(start)) / 86400000 : 0;
      const dates = linked
        ? { start: linkedDay, end: addDays(linkedDay, 1) }
        : selected && linkedOffice === selected.id && start && end && /^\d{4}-\d{2}-\d{2}$/.test(start)
          && /^\d{4}-\d{2}-\d{2}$/.test(end) && requestedDays > 0 && requestedDays <= 366
          ? { start, end } : periodDates(selected?.timezone || moscow, 7);
      const selection = { office_id: selected?.id ?? "", status: "", ...dates };
      change(selection);
      await refresh(selection, selected?.timezone, linked && linkedWork ? { id: linkedWork, open: true } : undefined);
      if (linkedOffice === filterValue.current.office_id && (portfolioTitle || recommendation) && window.peiCan("operations.create")) {
        setEditor({ start: filterValue.current.start, recommendation: recommendation?.slice(0, 350),
          portfolioTitle: portfolioTitle?.slice(0, 160), portfolioContext: portfolioContext?.slice(0, 400) });
      }
    }

    void initialize().catch((error: unknown) => { setInitialError(true); report(messageOf(error), true); });
    const timer = window.setInterval(() => {
      if (!document.hidden) void loadInbox(filterValue.current.office_id);
    }, 30000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!focus) return;
    const card = document.getElementById(`work-${focus.id}`);
    if (card && focus.open) {
      card.focus({ preventScroll: true });
      card.scrollIntoView({ block: "center" });
      const panel = card.querySelector<HTMLDetailsElement>(".operations-completion") ?? card.querySelector<HTMLDetailsElement>("details");
      if (panel) panel.open = true;
    } else if (card) {
      card.focus();
    } else if (focus.open) {
      report("Работа отсутствует в календаре выбранного отделения.", true);
    }
  }, [focus]);

  function show(selection: Filters, officeZone = office?.timezone, target?: FocusTarget) {
    setMessage(undefined);
    void refresh(selection, officeZone, target).catch((error: unknown) => report(messageOf(error), true));
  }

  function changeOffice(value: string) {
    nextCalendar.current++;
    nextInbox.current++;
    setLoading(false);
    setInbox(undefined);
    setCalendar(undefined);
    setEditor(undefined);
    setFocus(undefined);
    const selection = { ...filters, office_id: value };
    change(selection);
    show(selection, offices?.find((item) => item.id === value)?.timezone);
  }

  async function markRead(id: string) {
    try {
      await request("/api/operations/notifications/read", { office_id, id });
      if (office_id === filterValue.current.office_id) await loadInbox(office_id);
    } catch (error) {
      if (office_id === filterValue.current.office_id) {
        setInbox((previous) => ({ notices: previous?.notices ?? [], error: messageOf(error) }));
      }
    }
  }

  function openWork(notice: Notice) {
    const selection = { office_id, start: notice.planned_day, end: addDays(notice.planned_day, 1), status: "" };
    change(selection);
    show(selection, office?.timezone, { id: notice.work_id });
  }

  const mutate: Mutation = async <T,>(path: string, payload: unknown, success: (data: T) => string, after?: () => void) => {
    const sameOffice = () => office_id === filterValue.current.office_id;
    try {
      const data = await request<T>(path, payload);
      if (!sameOffice()) return;
      after?.();
      report(success(data));
      await refresh(filterValue.current, office?.timezone).catch(() => {
        if (sameOffice()) report("Изменение сохранено. Обновите календарь, чтобы увидеть результат.", true);
      });
    } catch (error) {
      if (!sameOffice()) return;
      const conflict = error instanceof RequestError && error.status === 409;
      report(error instanceof TypeError && path === "/api/operations/create"
        ? "Не удалось получить ответ сервера. Повторите сохранение с теми же данными: повторный запрос не создаст дубль."
        : conflict ? (path === "/api/operations/create" ? messageOf(error) : "Данные изменились. Календарь обновлён.") : messageOf(error), true);
      if (conflict) await refresh(filterValue.current, office?.timezone).catch((failure: unknown) => {
        if (sameOffice()) report(messageOf(failure), true);
      });
    }
  };

  async function complete(id: string) {
    if (office_id !== filterValue.current.office_id) return;
    report("Отчёт сохранён. Работа передана на проверку.");
    await refresh(filterValue.current, office?.timezone, { id });
  }

  async function generate(token: string) {
    const range = { office_id, start, end };
    if (!office_id || !valid(range)) return;
    await mutate<{ count?: number; created_count?: number; created?: unknown[]; works?: unknown[] }>(
      "/api/operations/generate", { ...range, token }, (data) => {
        const count = data.count ?? data.created_count ?? data.created?.length ?? data.works?.length ?? 0;
        return count ? `Создано работ: ${count}.` : "Новых работ за выбранный период нет.";
      },
    );
  }

  function closeEditor() {
    setEditor(undefined);
    newWork.current?.focus();
  }

  const workPlaceholder = initialError ? "Не удалось загрузить календарь." : offices?.length
    ? "Загружаем работы…" : offices ? "Добавьте отделение в реестр, чтобы планировать работы." : "Загружаем отделения…";
  const templatePlaceholder = initialError ? "Шаблоны недоступны." : calendar ? "Нет шаблонов для этого отделения."
    : offices && !office ? "Нет отделений." : "Загружаем шаблоны…";

  return <div className="content">
    <section className="page-header" aria-labelledby="title">
      <div><h1 id="title">Календарь работ</h1><p>Планируйте работы отделения и отмечайте выполнение.</p></div>
      <button ref={newWork} className="button button-primary" id="new-work" type="button"
        disabled={!office || !window.peiCan("operations.create")} onClick={() => setEditor({ start })}>Добавить работу</button>
    </section>
    {office && !window.peiCan("operations.create") && <p className="operations-hint">Для создания работы обратитесь к руководителю ОПС, сотруднику эксплуатации или администратору.</p>}
    {inbox && <Inbox key={office_id} notices={inbox.notices} zone={zone} error={inbox.error} openWork={openWork} markRead={markRead} />}
    <section className="card operations-filters" aria-label="Фильтры календаря">
      <form id="work-filters" className="operations-filter-grid" onSubmit={(event) => { event.preventDefault(); show(filters); }}>
        <SearchableSelect label="Отделение" id="operations-office" disabled={!offices?.length} value={office_id}
          onChange={changeOffice} options={[{ value: "", label: "Все доступные отделения" }, ...(offices ?? []).map((item) => ({ value: item.id, label: item.name || item.id }))]} />
        <label className="field">С даты<input name="start" id="operations-start" type="date" required value={start}
          onChange={(event) => change({ ...filters, start: event.target.value })} /></label>
        <label className="field">По дату включительно<input name="end" id="operations-end" type="date" required value={end ? addDays(end, -1) : ""}
          onChange={(event) => change({ ...filters, end: event.target.value ? addDays(event.target.value, 1) : "" })} /></label>
        <label className="field">Статус<select name="status" id="operations-status" value={status} onChange={(event) => {
          const selection = { ...filters, status: event.target.value };
          change(selection);
          show(selection);
        }}>
          <option value="">Все статусы</option><option value="overdue">Просрочено</option><option value="due_soon">Срок в течение суток</option>
          {Object.entries(statusNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <button className="button button-subtle" disabled={!offices?.length}>Показать</button>
      </form>
      <div className="operations-filter-foot">
        <p className="operations-hint">Обе даты включены в период. <span id="operations-zone">{calendar && `Часовой пояс: ${zone}.`}</span></p>
        <div className="operations-periods" aria-label="Быстрый выбор периода">
          {([[1, "День"], [7, "Неделя"], ["month", "Месяц"]] as const).map(([period, label]) =>
            <button className="button button-subtle" type="button" key={period} data-period={period} onClick={() => {
              const selection = { ...filters, ...periodDates(office?.timezone || zone, period) };
              change(selection);
              show(selection);
            }}>{label}</button>)}
          {demoPeriod && <button className="button button-subtle" type="button" onClick={() => { const selection = { ...filters, ...demoPeriod }; change(selection); show(selection); }}>Период демо</button>}
        </div>
      </div>
    </section>
    <p className="operations-message" id="operations-message" role="status" hidden={!message} data-error={message?.error}>{message?.text}</p>
    {editor && <WorkEditor labels={labels} editor={editor} office={office_id} mutate={mutate} close={closeEditor} />}
    <nav className="operations-periods" aria-label="Разделы работ">{([["calendar", "Календарь"], ["list", "Список"], ["templates", "Повторяющиеся"], ["acceptance", "Ожидают приёмки"], ["effect", "Проверка эффекта"]] as [WorkView, string][]).map(([key, label]) => <button key={key} type="button" className="button button-subtle" aria-pressed={view === key} onClick={() => setView(key)}>{label}</button>)}</nav>
    {view === "templates" ? office_id ? <Templates labels={labels} key={JSON.stringify([office_id, start, end])} templates={calendar?.templates ?? []} placeholder={templatePlaceholder} office={office_id} start={start} end={end} zone={office?.timezone ?? moscow} mutate={mutate} generate={generate} /> : <p>Выберите отделение, чтобы открыть его шаблоны.</p> :
      <WorkListing labels={labels} calendar={calendar} busy={loading} placeholder={workPlaceholder} mutate={mutate} onComplete={complete} view={view} offices={offices ?? []} />}
  </div>;
}

createRoot(document.getElementById("root")!).render(<Operations />);
