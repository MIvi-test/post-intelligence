import { type FormEvent, useEffect, useRef, useState } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";

const resources = {
  electricity: "Электричество",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
const metrics = {
  relative_percent: "Превышение, %",
  excess: "Превышение в единицах",
  cost_rub: "Сумма, ₽",
  days: "Дней",
};
const statuses = {
  draft: "Черновик",
  active: "Активно",
  disabled: "Отключено",
};
const actions = {
  draft: "Сохранён черновик",
  active: "Активировано",
  disabled: "Отключено",
  executed: "Выполнен запуск",
};
const outcomes = {
  applied: "Обработан",
  duplicate: "Уже учтён",
  cooldown: "Пропущен из-за паузы",
};
const plannedActions = {
  candidate: "Предлагается зарегистрировать сигнал",
  duplicate: "Уже учтён",
  cooldown: "Пауза между действиями",
  skipped: "Условия не выполнены",
};
const number = new Intl.NumberFormat("ru", { maximumFractionDigits: 4 });
const api = "/api/automation";
const maxActionCount = 10;

type Resource = keyof typeof resources;
type Metric = keyof typeof metrics;
type RuleStatus = keyof typeof statuses;
type Outcome = {
  status: keyof typeof outcomes;
  incident_id: string;
  episode: string;
};
type Condition = { metric: Metric; minimum: string };
type Spec = {
  name: string;
  resource: Resource;
  logic: "all" | "any";
  cooldown_days: number;
  conditions: Condition[];
};
type Rule = {
  id: string;
  owner: string;
  version: number;
  status: RuleStatus;
  spec: Spec;
};
type RecordDetails = {
  rule: Rule;
  revisions: { version: number; spec: Spec; actor: string }[];
  journal: {
    recorded_at: string;
    event: keyof typeof actions;
    version: number;
    actor: string;
    detail: { outcomes?: Outcome[] };
  }[];
};
type Draft = Omit<Spec, "conditions" | "cooldown_days"> & {
  cooldown_days: string;
  thresholds: Record<Metric, string>;
};
type Range = { start: string; end: string };
type Plan = Range & {
  token: string;
  data_status: string;
  match_count: number;
  episodes: {
    episode: string;
    start: string;
    end_exclusive: string;
    matched: boolean;
    planned_action?: {status: keyof typeof plannedActions; incident_id?: string};
    checks: (Condition & { value: string | number | null; passed: boolean })[];
  }[];
};
type OfficeOptions = {
  offices: { id: string; name: string }[];
  date_max: string;
};

const metricKeys = Object.keys(metrics) as Metric[];

function makeDraft(spec?: Spec): Draft {
  const thresholds = {
    relative_percent: "",
    excess: "",
    cost_rub: "",
    days: "",
  };
  for (const condition of spec?.conditions ?? [])
    thresholds[condition.metric] = condition.minimum;
  return {
    name: spec?.name ?? "",
    resource: spec?.resource ?? "electricity",
    logic: spec?.logic ?? "all",
    cooldown_days: String(spec?.cooldown_days ?? 0),
    thresholds,
  };
}

function ruleVersion(rule: Rule) {
  return {
    id: rule.id,
    expected_version: rule.version,
    expected_status: rule.status,
  };
}

async function request<T>(
  url: string,
  body?: Record<string, unknown>,
): Promise<T> {
  const response = await fetch(
    url,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}

function Automation() {
  const [officeId, setOfficeId] = useState("");
  const [offices, setOffices] = useState<OfficeOptions["offices"]>([]);
  const [rules, setRules] = useState<Rule[]>([]);
  const [rulesLoaded, setRulesLoaded] = useState(false);
  const [record, setRecord] = useState<RecordDetails>();
  const [draft, setDraft] = useState(makeDraft);
  const [range, setRange] = useState<Range>({ start: "", end: "" });
  const [plan, setPlan] = useState<Plan>();
  const [result, setResult] = useState<Outcome[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [canCreate, setCanCreate] = useState(false);
  const activeOperation = useRef(false);
  const rangeRevision = useRef(0);
  const nameInput = useRef<HTMLInputElement>(null);
  const current = record?.rule;

  function invalidate() {
    setPlan(undefined);
    setResult([]);
  }

  function showRecord(next?: RecordDetails) {
    invalidate();
    setRecord(next);
    setDraft(makeDraft(next?.rule.spec));
  }

  async function perform(operation: () => Promise<void>) {
    if (activeOperation.current) return;
    activeOperation.current = true;
    setBusy(true);
    setMessage("");
    try {
      await operation();
    } catch (error) {
      setMessage((error as Error).message);
    } finally {
      activeOperation.current = false;
      setBusy(false);
    }
  }

  async function loadRules(id: string) {
    setRulesLoaded(false);
    setRules([]);
    showRecord();
    const data = await request<{ rules: Rule[] }>(
      api + "?" + new URLSearchParams({ office_id: id }),
    );
    setRules(data.rules);
    setRulesLoaded(true);
  }

  useEffect(() => {
    void perform(async () => {
      await window.peiSession;
      if (!window.peiCan("automation.manage")) {
        setMessage("У вашей роли нет доступа к конструктору правил.");
        return;
      }
      setCanCreate(window.peiCan("operations.create"));
      const options = await request<OfficeOptions>(
        "/api/demo/simulation/office/options",
      );
      if (!options.offices.length) {
        setMessage("В вашей области нет доступных отделений.");
        return;
      }
      const end = new Date(options.date_max + "T00:00:00Z");
      const quarter = new Date(
        Date.UTC(
          end.getUTCFullYear(),
          Math.floor(end.getUTCMonth() / 3) * 3,
          1,
        ),
      );
      end.setUTCDate(end.getUTCDate() + 1);
      setRange({
        start: quarter.toISOString().slice(0, 10),
        end: end.toISOString().slice(0, 10),
      });
      setOffices(options.offices);
      setOfficeId(options.offices[0].id);
      await loadRules(options.offices[0].id);
    });
  }, []);

  function applyRecord(updated: RecordDetails) {
    setRules((existing) =>
      [
        ...existing.filter((rule) => rule.id !== updated.rule.id),
        updated.rule,
      ].sort((first, second) => first.id.localeCompare(second.id)),
    );
    showRecord(updated);
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!rulesLoaded || current?.status === "active") return;
    void perform(async () => {
      const conditions = metricKeys
        .filter((key) => draft.thresholds[key].trim())
        .map((key) => ({
          metric: key,
          minimum: draft.thresholds[key].trim(),
        }));
      const updated = await request<RecordDetails>(api + "/save", {
        ...(current ? ruleVersion(current) : {}),
        office_id: officeId,
        name: draft.name,
        resource: draft.resource,
        logic: draft.logic,
        cooldown_days: Number(draft.cooldown_days),
        conditions,
      });
      applyRecord(updated);
      setMessage("Черновик сохранён.");
    });
  }

  function changeStatus(status: "active" | "disabled") {
    if (!current) return;
    void perform(async () => {
      const updated = await request<RecordDetails>(api + "/status", {
        ...ruleVersion(current),
        status,
      });
      applyRecord(updated);
      setMessage(
        status === "active" ? "Правило активно." : "Правило отключено.",
      );
    });
  }

  function changeDate(key: keyof Range, value: string) {
    rangeRevision.current += 1;
    setRange((previous) => ({ ...previous, [key]: value }));
    invalidate();
  }

  function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!current) return;
    void perform(async () => {
      invalidate();
      setMessage("Считаем суточные отклонения…");
      const revision = rangeRevision.current;
      const response = await request<Plan>(api + "/preview", {
        ...ruleVersion(current),
        ...range,
      });
      if (rangeRevision.current !== revision) {
        setMessage("Период изменился. Повторите пробный запуск.");
        return;
      }
      setPlan(response);
      setMessage("Пробный запуск завершён.");
    });
  }

  const canExecute =
    current?.status === "active" &&
    canCreate &&
    plan &&
    plan.match_count > 0 &&
    plan.match_count <= maxActionCount;
  function execute() {
    if (!current || !plan || !canExecute) return;
    void perform(async () => {
      setMessage("Применяем правило…");
      const { start, end, token } = plan;
      const executed = await request<{ outcomes: Outcome[] }>(
        api + "/execute",
        {
          ...ruleVersion(current),
          start,
          end,
          token,
        },
      );
      setPlan(undefined);
      setResult(executed.outcomes);
      setRecord(
        await request<RecordDetails>(
          api + "/" + encodeURIComponent(current.id),
        ),
      );
      const count = (status: Outcome["status"]) => executed.outcomes.filter(outcome => outcome.status === status).length;
      setMessage(`Обработано: ${count("applied")}. Повторов: ${count("duplicate")}. Пропущено из-за паузы: ${count("cooldown")}.`);
    });
  }

  function updateThreshold(metric: Metric, value: string) {
    setDraft({
      ...draft,
      thresholds: { ...draft.thresholds, [metric]: value },
    });
  }

  return (
    <>
      <section className="page-header">
        <div>
          <h1>Правила автоматизации</h1>
          <p>Правило проверяет эпизоды перерасхода для выбранного отделения и ресурса. Задайте пороги, сохраните правило и выполните пробный запуск за нужный период.</p>
        </div>
      </section>
      <p id="rules-message" role="status" aria-live="polite">
        {message}
      </p>
      {offices.length > 0 && (
        <div id="rules-workspace">
          <section className="card registry-card" aria-label="Выбор правила">
            <div className="registry-edit-grid">
              <label className="field">
                Отделение
                <select
                  id="rule-office"
                  value={officeId}
                  disabled={busy}
                  onChange={(event) => {
                    const id = event.target.value;
                    void perform(async () => {
                      setOfficeId(id);
                      await loadRules(id);
                    });
                  }}
                >
                  {offices.map((office) => (
                    <option key={office.id} value={office.id}>
                      {office.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                Правило
                <select
                  id="rule-choice"
                  value={current?.id ?? ""}
                  disabled={busy || !rulesLoaded}
                  onChange={(event) => {
                    const id = event.target.value;
                    void perform(async () => {
                      showRecord();
                      if (id) {
                        showRecord(await request<RecordDetails>(
                          api + "/" + encodeURIComponent(id),
                        ));
                      }
                    });
                  }}
                >
                  <option value="">Новое правило</option>
                  {rules.map((rule) => (
                    <option key={rule.id} value={rule.id}>
                      {rule.spec.name} · {statuses[rule.status]}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <p id="rule-info">
              {current
                ? `${statuses[current.status]} · версия ${current.version} · владелец ${current.owner}`
                : rulesLoaded && "Настройте условие и сохраните черновик."}
            </p>
            {!busy && !rulesLoaded && (
              <button
                type="button"
                className="button button-subtle"
                onClick={() => void perform(() => loadRules(officeId))}
              >
                Загрузить правила снова
              </button>
            )}
          </section>
          <section className="card registry-card">
            <h2>Когда, если и тогда</h2>
            <form id="rule-editor" onSubmit={save}>
              <fieldset
                id="rule-fields"
                disabled={busy || !rulesLoaded || current?.status === "active"}
              >
                <div className="registry-edit-grid">
                  <label className="field">
                    Название
                    <input
                      name="name"
                      ref={nameInput}
                      value={draft.name}
                      maxLength={100}
                      required
                      onChange={(event) =>
                        setDraft({ ...draft, name: event.target.value })
                      }
                    />
                  </label>
                  <label className="field">
                    Ресурс
                    <select
                      name="resource"
                      value={draft.resource}
                      onChange={(event) =>
                        setDraft({
                          ...draft,
                          resource: event.target.value as Resource,
                        })
                      }
                    >
                      {Object.entries(resources).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="field">
                    Условия
                    <select
                      name="logic"
                      value={draft.logic}
                      onChange={(event) =>
                        setDraft({
                          ...draft,
                          logic: event.target.value as Spec["logic"],
                        })
                      }
                    >
                      <option value="all">Все (И)</option>
                      <option value="any">Хотя бы одно (ИЛИ)</option>
                    </select>
                  </label>
                  <label className="field">
                    Пауза между действиями, дней
                    <input
                      type="number"
                      name="cooldown_days"
                      min={0}
                      max={90}
                      value={draft.cooldown_days}
                      required
                      onChange={(event) =>
                        setDraft({
                          ...draft,
                          cooldown_days: event.target.value,
                        })
                      }
                    />
                  </label>
                </div>
                <p>
                  Когда суточная диагностика нашла эпизод, сравнить его
                  показатели с заполненными порогами. Хотя бы один порог
                  обязателен.
                </p>
                <div className="registry-edit-grid">
                  <label className="field">
                    Превышение, %
                    <input
                      name="relative_percent"
                      inputMode="decimal"
                      placeholder="Например, 25"
                      value={draft.thresholds.relative_percent}
                      onChange={(event) =>
                        updateThreshold("relative_percent", event.target.value)
                      }
                    />
                  </label>
                  <label className="field">
                    Превышение, единиц ресурса
                    <input
                      name="excess"
                      inputMode="decimal"
                      value={draft.thresholds.excess}
                      onChange={(event) =>
                        updateThreshold("excess", event.target.value)
                      }
                    />
                  </label>
                  <label className="field">
                    Оценка стоимости, ₽
                    <input
                      name="cost_rub"
                      inputMode="decimal"
                      value={draft.thresholds.cost_rub}
                      onChange={(event) =>
                        updateThreshold("cost_rub", event.target.value)
                      }
                    />
                  </label>
                  <label className="field">
                    Длительность, дней
                    <input
                      name="days"
                      type="number"
                      min={1}
                      max={366}
                      step={1}
                      value={draft.thresholds.days}
                      onChange={(event) =>
                        updateThreshold("days", event.target.value)
                      }
                    />
                  </label>
                </div>
                <p>
                  Действие после подтверждения запуска — зарегистрировать
                  инцидент.
                </p>
                <button type="submit" className="button button-primary">
                  Сохранить черновик
                </button>
              </fieldset>
            </form>
            <div className="lab-actions">
              {current && current.status !== "active" && canCreate && (
                <button
                  id="rule-activate"
                  type="button"
                  className="button button-primary"
                  disabled={busy}
                  onClick={() => changeStatus("active")}
                >
                  Активировать
                </button>
              )}
              {current?.status === "active" && (
                <button
                  id="rule-disable"
                  type="button"
                  className="button button-subtle"
                  disabled={busy}
                  onClick={() => changeStatus("disabled")}
                >
                  Отключить
                </button>
              )}
            </div>
          </section>
          {record && (
            <section id="rule-test" className="card registry-card">
              <h2>Проверка и запуск на архиве</h2>
              <form
                id="rule-preview"
                className="registry-edit-grid"
                onSubmit={preview}
              >
                <label className="field">
                  Начало периода
                  <input
                    name="start"
                    type="date"
                    value={range.start}
                    required
                    onChange={(event) =>
                      changeDate("start", event.target.value)
                    }
                  />
                </label>
                <label className="field">
                  Конец периода (не включается)
                  <input
                    name="end"
                    type="date"
                    value={range.end}
                    required
                    onChange={(event) => changeDate("end", event.target.value)}
                  />
                </label>
                <div>
                  <button className="button button-subtle" disabled={busy}>
                    Пробный запуск
                  </button>
                </div>
              </form>
              <p id="rule-preview-status" aria-live="polite">
                {plan &&
                  (plan.data_status === "available"
                    ? `Совпало эпизодов ${plan.match_count}. Инциденты при проверке не создаются.`
                    : plan.data_status === "not_applicable"
                      ? "Выбранный ресурс не учитывается в этом отделении."
                      : "Недостаточно суточных показаний для расчёта ожидаемого расхода. Выберите период с сопоставимыми данными.")}
              </p>
              <ul id="rule-episodes">
                {plan?.episodes.map((row) => (
                  <li key={row.episode}>
                    {displayCalendarDate(row.start)} — {displayCalendarDate(row.end_exclusive)} ·{" "}
                    {row.planned_action ? plannedActions[row.planned_action.status] : row.matched ? "Подходит" : "Пропущен"} ·{" "}
                    {row.checks
                      .map(
                        (check) =>
                          `${metrics[check.metric]} ${check.value == null ? "нет данных" : number.format(Number(check.value))} / порог ${check.minimum}${check.passed ? " ✓" : ""}`,
                      )
                      .join(", ")}
                    {row.planned_action?.incident_id && <> · <a href={"/incidents?" + new URLSearchParams({ id: row.planned_action.incident_id })}>Связанный инцидент</a></>}
                  </li>
                ))}
              </ul>
              {canExecute && (
                <button
                  id="rule-execute"
                  type="button"
                  className="button button-primary"
                  disabled={busy}
                  onClick={execute}
                >
                  Применить к эпизодам ({plan.match_count})
                </button>
              )}
              <ul id="rule-outcomes">
                {result.map((row) => (
                  <li key={row.episode}>
                    <a
                      href={
                        "/incidents?" +
                        new URLSearchParams({ id: row.incident_id })
                      }
                    >
                      {outcomes[row.status]} · инцидент
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {record && (
            <section id="rule-history" className="card registry-card">
              <h2>История правила</h2>
              <h3>Версии</h3>
              <ol id="rule-versions">
                {record.revisions.map((item) => (
                  <li key={item.version}>
                    Версия {item.version} · {item.spec.name} ·{" "}
                    {item.spec.resource} ·{" "}
                    {item.spec.conditions
                      .map(
                        (condition) =>
                          `${metrics[condition.metric]} ≥ ${condition.minimum}`,
                      )
                      .join(item.spec.logic === "all" ? " и " : " или ")}{" "}
                    · {item.actor}{" "}
                    {record.rule.status !== "active" &&
                      item.version !== record.rule.version && (
                        <button
                          type="button"
                          className="button button-subtle"
                          disabled={busy}
                          onClick={() => {
                            setDraft(makeDraft(item.spec));
                            setMessage(
                              `Версия ${item.version} загружена в редактор. Сохраните её как новый черновик.`,
                            );
                            nameInput.current?.focus();
                          }}
                        >
                          В редактор
                        </button>
                      )}
                  </li>
                ))}
              </ol>
              <h3>Журнал действий</h3>
              <ol id="rule-journal">
                {record.journal.map((item, index) => (
                  <li
                    key={`${item.recorded_at}-${item.event}-${item.version}-${index}`}
                  >
                    {new Date(item.recorded_at).toLocaleString("ru")} ·{" "}
                    {actions[item.event]} · v{item.version} · {item.actor}
                    {item.detail.outcomes?.length
                      ? ` · ${item.detail.outcomes.map((row) => outcomes[row.status]).join(", ")}`
                      : ""}
                  </li>
                ))}
              </ol>
            </section>
          )}
        </div>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Automation />);
