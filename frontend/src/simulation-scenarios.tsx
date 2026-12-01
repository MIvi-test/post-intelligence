import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { displayCalendarDate } from "./resource-periods";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { ClosureFields, closureParameters } from "./simulation-closure-fields";

type ScenarioName = "modernization" | "closure" | "crisis" | "monte-carlo";
type Snapshot = {
  snapshot_id: string;
  snapshot_version: string | number;
  versions: Record<string, string>;
  scope?: {region_id?: string; group_id?: string; office_ids: string[]; as_of?: string; event_date?: string; incident_count?: number};
  selected_asset?: {id: string; office_id: string};
};
type Value = { value: number | null };
type Comparison = Record<string, { baseline: Value; variant: Value; delta: number | null; unit: string }>;
type ScenarioResult = Snapshot & { horizon: { working_days: number }; comparison: Comparison };
type Row = readonly [string, ...ReactNode[]];
type Field = {
  name: string;
  label: string;
  type: "number" | "date" | "select";
  defaultValue?: number | string;
  min?: number | string;
  max?: number | string;
  step?: number | string;
  options?: readonly string[];
};

const formats: Record<string, Intl.NumberFormatOptions> = {
  workday: { maximumFractionDigits: 5 },
  hour: { maximumFractionDigits: 4 },
  failures: { maximumFractionDigits: 4 },
  jobs: { maximumFractionDigits: 5 },
  "jobs/workday": { maximumFractionDigits: 5 },
  "RUB/workday": { maximumFractionDigits: 2 },
  RUB: { maximumFractionDigits: 2 },
  probability: { style: "percent", maximumFractionDigits: 4 },
  ratio: { style: "percent", maximumFractionDigits: 2 },
};
const oneDecimal = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const points = new Intl.NumberFormat("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 4 });

function metric(value: number | null, unit: string, delta = false) {
  if (value == null) return "н/д";
  if (delta && (unit === "probability" || unit === "ratio")) return `${points.format(value * 100)} п. п.`;
  return new Intl.NumberFormat("ru-RU", {
    ...formats[unit], signDisplay: delta ? "exceptZero" : "auto",
  }).format(value);
}

function comparisonRows(labels: [string, string][], comparison: Comparison): Row[] {
  return labels.map(([key, label]) => {
    const { baseline, variant, delta, unit } = comparison[key];
    const change = metric(delta, unit, true);
    return [
      label, metric(baseline.value, unit), metric(variant.value, unit),
      delta == null ? change : <span className="delta-pill" data-dir={delta > 0 ? "up" : delta < 0 ? "down" : "zero"}>{change}</span>,
    ];
  });
}

function ResultsTable({ id, label, headers, rows }: { id: string; label: string; headers: string[]; rows: Row[] }) {
  return (
    <div className="table-wrap lab-table" tabIndex={0} aria-label={label}>
      <table>
        <thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
        <tbody id={id}>
          {rows.map(([label, ...cells]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              {cells.map((cell, index) => <td key={headers[index + 1]}>{cell}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function describeSnapshot(result: ScenarioResult) {
  return `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${Object.values(result.versions).join(", ")}`;
}

function download(name: ScenarioName, data: Snapshot) {
  const file = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = `pei-${name}-simulation.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type ScenarioConfig<Result extends Snapshot> = {
  name: ScenarioName;
  title: string;
  heading: string;
  description: string;
  inputHeading: string;
  details: string;
  fields: readonly Field[];
  resultHeading?: string;
  describe: (result: Result) => string;
  renderResult: (result: Result) => ReactNode;
  related?: ReactNode;
};

type Run<Result> =
  | { status: "idle" | "pending" }
  | { status: "error"; message: string }
  | { status: "done"; result: Result; description: string; content: ReactNode };

function Scenario<Result extends Snapshot>(config: ScenarioConfig<Result>) {
  const { name, title, heading, description, inputHeading, details, fields, resultHeading, related } = config;
  const [run, setRun] = useState<Run<Result>>({ status: "idle" });
  const [offices, setOffices] = useState<{id: string; region_id: string; group_id?: string; name?: string; code?: string}[]>([]);
  const [officeOptionsStatus, setOfficeOptionsStatus] = useState<"loading" | "ready" | "error">("loading");
  const [scopeMode, setScopeMode] = useState<"example" | "scope" | "">("");
  const [region, setRegion] = useState("");
  const [group, setGroup] = useState("");
  const scope = scopeMode === "scope" && (region || group) ? { ...(region ? { region_id: region } : {}), ...(group ? { group_id: group } : {}) } : undefined;
  const scopedClosure = name === "closure" && Boolean(scope);
  const scopedOffices = offices.filter((office) => (!region || office.region_id === region) && (!group || office.group_id === group));
  useEffect(() => {
    fetch("/api/demo/simulation/office/options").then(response => {
      if (!response.ok) throw new Error("options");
      return response.json();
    }).then(data => {
      if (!Array.isArray(data.offices)) throw new Error("options");
      setOffices(data.offices);
      setOfficeOptionsStatus("ready");
    }).catch(() => setOfficeOptionsStatus("error"));
  }, [name]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (run.status === "pending") return;
    if (!scopeMode) {
      setRun({ status: "error", message: "Выберите учебный пример или расчёт по области или группе." });
      return;
    }
    if (scopeMode === "scope" && officeOptionsStatus !== "ready") {
      setRun({ status: "error", message: officeOptionsStatus === "loading" ? "Дождитесь загрузки областей и групп." : "Не удалось загрузить области и группы. Обновите страницу для повторной попытки." });
      return;
    }
    if (scopeMode === "scope" && !scope) {
      setRun({ status: "error", message: "Выберите область или группу для расчёта." });
      return;
    }
    const form = event.currentTarget;
    setRun({ status: "pending" });
    try {
      const body = scopedClosure ? closureParameters(form) : Object.fromEntries(fields.map((field) => {
        const input = form.elements.namedItem(field.name) as HTMLInputElement | HTMLSelectElement;
        if (!input) return [field.name, Number(field.defaultValue)];
        return [field.name, input instanceof HTMLInputElement && field.type === "number" ? input.valueAsNumber : input.value];
      }));
      const response = await fetch(`/api/demo/simulation/${name}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, scope }),
      });
      const payload = await response.json();
      if (!response.ok) {
        setRun({ status: "error", message: payload?.error || "Расчёт завершился ошибкой." });
        return;
      }
      const result = payload as Result;
      setRun({ status: "done", result, description: config.describe(result), content: config.renderResult(result) });
    } catch {
      setRun({ status: "error", message: "Не удалось получить результат. Повторите расчёт." });
    }
  }

  const message = run.status === "error" ? run.message : {
    idle: "Ещё не запускалось", pending: "Идёт расчёт…", done: "Расчёт завершён.",
  }[run.status];

  return (
    <>
      <a className="skip-link" href="#main">К основному содержанию</a>
      <aside className="rail">
        <div className="identity">
          <div className="identity-mark" aria-hidden="true"><span /><span /><span /></div>
          <div><strong>Post Energy Intelligence</strong><span>Управление эффективностью почтовой сети</span></div>
        </div>
        <nav className="rail-nav" aria-label="Разделы">
          <a href="/">Обзор</a>
          <a href="/registry">Реестр ОПС</a>
          <a href="/operations">Календарь работ</a>
          <a href="/simulation" className="rail-current">Симуляция</a>
        </nav>
      </aside>
      <main id="main">
        <header className="topbar">
          <div className="topbar-location"><a href="/simulation">Симуляция</a><span aria-hidden="true">/</span><strong>{title}</strong></div>
          <label className="theme-picker">Тема
            <select data-theme-picker>
              <option value="system">Системная</option><option value="light">Светлая</option><option value="dark">Тёмная</option>
            </select>
          </label>
        </header>
        <div className="content">
          <section className="page-header">
            <div><h1>{heading}</h1><p>{description}</p></div>
            <span className="source-pill"><span aria-hidden="true" />Синтетические данные</span>
          </section>
          {related}
          <section className="card lab-card" aria-labelledby="input-title">
            <h2 id="input-title">{name === "modernization" && scope ? "Замена оборудования" : inputHeading}</h2>
            <p className="lab-details">{scopedClosure ? "Модель использует посещения и часы работы выбранных ОПС за период. Укажите пропускную способность и долю переноса потока." : name === "modernization" && scope ? "Рассчитываются активные архивные позиции выбранных отделений. Вероятность отказа приблизительная; возраст и срок службы взяты из архива." : name === "crisis" && scope ? "Вход модели — архивные аварии выбранных отделений с оценкой потерь и длительностью восстановления." : name === "monte-carlo" && scope ? "Используются архивные аварии выбранных отделений; вариант добавляет задержку к восстановлению." : details}</p>
            <form id={`${name}-form`} className="lab-form" onSubmit={submit}>
              <fieldset>
                <legend>Данные для расчёта</legend>
                <label><input type="radio" name="scope-mode" value="example" required checked={scopeMode === "example"} disabled={run.status === "pending"} onChange={() => { setScopeMode("example"); setRun({status: "idle"}); }} /> Учебный пример</label>{" "}
                <label><input type="radio" name="scope-mode" value="scope" checked={scopeMode === "scope"} disabled={run.status === "pending"} onChange={() => { setScopeMode("scope"); setRun({status: "idle"}); }} /> По области или группе</label>
              </fieldset>
              {scopeMode === "example" && <p>Используются условные данные учебного примера.</p>}
              {scopeMode === "scope" && <>
                {officeOptionsStatus === "loading" && <p role="status">Загрузка областей и групп…</p>}
                {officeOptionsStatus === "error" && <p role="status">Не удалось загрузить области и группы. Обновите страницу для повторной попытки.</p>}
                {officeOptionsStatus === "ready" && <>
                  <p>Выберите хотя бы область или группу.</p>
                  <label className="field">Область<select disabled={run.status === "pending"} value={region} onChange={event => { setRegion(event.target.value); setGroup(""); setRun({status: "idle"}); }}>
                    <option value="">Не выбрана</option>
                    {[...new Set(offices.map(office => office.region_id))].sort().map(value => <option key={value} value={value}>{value}</option>)}
                  </select></label>
                  <label className="field">Группа из реестра<select disabled={run.status === "pending"} value={group} onChange={event => { setGroup(event.target.value); setRun({status: "idle"}); }}>
                    <option value="">Не выбрана</option>
                    {[...new Set(offices.filter(office => !region || office.region_id === region).map(office => office.group_id).filter((value): value is string => !!value))].sort().map(value => <option key={value} value={value}>{value}</option>)}
                  </select></label>
                </>}
                {name === "modernization" && (region || group) && <p>Замене подлежит самая старая активная позиция выбранных ОПС на 1 января 2026 года; указанная стоимость относится к одной позиции.</p>}
                {name === "monte-carlo" && (region || group) && <p>Каждая пара случайно выбирает архивную аварию выбранных ОПС; её длительность и оценка потерь используются совместно.</p>}
                {name === "crisis" && (region || group) && <p>Аварии 20 января 2026 года берутся из архива, считаются одновременно поступившими; бригады, запасы и доставка условные, время пути не учитывается.</p>}
              </>}
              {scopedClosure ? <ClosureFields key={`${region}/${group}`} offices={scopedOffices} /> : fields.filter(field => !(name === "monte-carlo" && scope && ["repair_low", "repair_high", "loss_rate"].includes(field.name))).map((field) => (
                <label className="field" key={field.name}>
                  {field.label}
                  {field.type === "select" ? (
                    <select name={field.name}>
                      {field.options?.map((option) => <option key={option} value={option}>ОПС {option}</option>)}
                    </select>
                  ) : (
                    <input name={field.name} type={field.type} defaultValue={field.defaultValue}
                      min={field.min} max={field.max} step={field.step} required />
                  )}
                </label>
              ))}
              <button className="button button-primary" type="submit" disabled={run.status === "pending"}>Сравнить</button>
            </form>
            <p id={`${name}-status`} className="import-status lab-status" data-tone={run.status === "error" ? "error" : undefined} role="status">
              {message}
            </p>
          </section>
          <section id={`${name}-results`} className="card lab-card" aria-labelledby="result-title" hidden={run.status !== "done"}>
            <h2 id="result-title">{resultHeading ?? "Результаты сравнения"}</h2>
            {run.status === "done" && <>
              <p id={`${name}-versions`} className="lab-details">{run.description}</p>
              {scopeMode === "example" && <p>Учебный пример · условные данные.</p>}
              {run.result.scope && <p>Область {run.result.scope.region_id || "все доступные"} · группа {run.result.scope.group_id || "все группы"} · ОПС {run.result.scope.office_ids.length}. {run.result.selected_asset ? `Срез ${displayCalendarDate(run.result.scope.as_of)}; замена ${run.result.selected_asset.id}, ОПС ${run.result.selected_asset.office_id}.` : run.result.scope.incident_count != null && `Аварий${run.result.scope.event_date ? ` на ${displayCalendarDate(run.result.scope.event_date)}` : " в архивной выборке"} · ${run.result.scope.incident_count}.`}</p>}
              {run.content}
              <div className="lab-actions">
                <button id={`${name}-export`} className="button button-subtle" type="button" onClick={() => download(name, run.result)}>
                  Скачать входы и результаты (JSON)
                </button>
              </div>
            </>}
          </section>
        </div>
      </main>
    </>
  );
}

const modernization: ScenarioConfig<ModernizationResult> = {
  name: "modernization",
  title: "Модернизация",
  heading: "Модернизация оборудования",
  description: "Сравнение сохранения и замены оборудования за 2026 год.",
  inputHeading: "Замена вентиляции",
  details: "В условном ОПС DEMO-A работает установка возрастом 8 лет. Новая установка начинает работу с нулевого возраста; параметры надёжности Вейбулла одинаковы для обеих установок. Риск учитывает первый отказ до и после замены, повторные отказы не моделируются.",
  fields: [
    { name: "date", label: "Дата замены в 2026 году", type: "date", defaultValue: "2026-07-02", min: "2026-01-01", max: "2026-12-31" },
    { name: "capex", label: "Стоимость замены, ₽", type: "number", defaultValue: "500000", min: "0", max: "100000000", step: "0.01" },
  ],
  describe: describeSnapshot,
  renderResult: renderModernization,
};

const closure: ScenarioConfig<ClosureResult> = {
  name: "closure",
  title: "Закрытие ОПС",
  heading: "Закрытие отделения",
  description: "Оценка перераспределения посетителей и очередей соседних ОПС.",
  inputHeading: "Параметры сценария",
  details: "В базе открыты четыре ОПС. Сценарий закрывает одно из них на год и распределяет его поток по заданным долям. При закрытии A отделения B, C и D получают 50%, 30% и 20% потока соответственно. При выборе B, C или D 10% потока остаётся потерянным или отложенным.",
  resultHeading: "Поток и очереди",
  fields: [
    { name: "office", label: "Закрываемое ОПС", type: "select", options: ["A", "B", "C", "D"] },
  ],
  describe: describeSnapshot,
  renderResult: renderClosure,
};

const crisis: ScenarioConfig<CrisisResult> = {
  name: "crisis",
  title: "Региональная авария",
  heading: "Региональная авария",
  description: "Сравнение времени поставки запчастей при общем потоке аварийных заявок.",
  inputHeading: "Поставка в кризисный период",
  details: "Горизонт — 48 часов от начала аварии; в базе поставка двух модулей происходит на 24-м часу. В начале три заявки и один модуль, ещё одна заявка поступает на 6-м часу. Две бригады работают в смены 0–8 и 24–32 часа; только первая выполняет электромонтаж. Поездки и ремонт должны целиком поместиться в смену. Потери начисляются по открытым заявкам до восстановления или конца горизонта.",
  related: <nav className="lab-nav" aria-label="Связанные расчёты"><a className="button button-subtle" href="/navigation">Сравнить маршруты бригады</a></nav>,
  fields: [
    { name: "delivery_hour", label: "Поставка в варианте, час от начала", type: "number", defaultValue: "4", min: "0", max: "48", step: "0.5" },
  ],
  describe: describeSnapshot,
  renderResult: renderCrisis,
};

const monteCarlo: ScenarioConfig<MonteCarloResult> = {
  name: "monte-carlo",
  title: "Монте-Карло",
  heading: "Время восстановления",
  description: "Сравнение двух сценариев методом Монте-Карло.",
  inputHeading: "Параметры сценария",
  details: "Время ремонта по одной заявке равномерно распределено между заданными границами. База и вариант используют одну и ту же длительность ремонта в каждой паре. Вариант добавляет фиксированную задержку. Потери равны времени восстановления, умноженному на ставку.",
  fields: [
    { name: "seed", label: "Начальное число (seed)", type: "number", defaultValue: "183", min: "0", max: "2147483647", step: "1" },
    { name: "n", label: "Число пар", type: "number", defaultValue: "1000", min: "1", max: "1000", step: "1" },
    { name: "repair_low", label: "Минимальное время ремонта, ч", type: "number", defaultValue: "1", min: "0", max: "168", step: "any" },
    { name: "repair_high", label: "Максимальное время ремонта, ч", type: "number", defaultValue: "2", min: "0", max: "168", step: "any" },
    { name: "delay", label: "Задержка в варианте, ч", type: "number", defaultValue: "1", min: "0", max: "168", step: "any" },
    { name: "sla", label: "Срок восстановления по SLA, ч", type: "number", defaultValue: "2", min: "0", max: "336", step: "any" },
    { name: "loss_rate", label: "Ставка потерь, ₽/ч", type: "number", defaultValue: "100", min: "0", max: "1000000", step: "any" },
    { name: "budget", label: "Лимит потерь, ₽", type: "number", defaultValue: "250", min: "0", max: "336000000", step: "any" },
  ],
  describe: describeMonteCarlo,
  renderResult: renderMonteCarlo,
};

type Risk = { id: string; office_id: string; probability: number; novelty_pct: number };
type ModernizationSide = { analytical: { risks: Risk[] }; offices: Record<string, { risks: Risk[] }> };
type ModernizationResult = ScenarioResult & { baseline: ModernizationSide; variant: ModernizationSide };

function renderModernization(result: ModernizationResult) {
  const chosen = result.selected_asset;
  const officeId = chosen?.office_id ?? result.baseline.analytical.risks[0].office_id;
  const baseline = result.baseline.offices[officeId].risks.find(risk => !chosen || risk.id === chosen.id)!;
  const variant = result.variant.offices[officeId].risks.find(risk => !chosen || risk.id === chosen.id)!;
  const rows: Row[] = [
    ["Риск первого отказа за период",
      metric(baseline.probability, "probability"), metric(variant.probability, "probability"),
      metric(variant.probability - baseline.probability, "probability", true)],
    ["Индекс новизны к концу года",
      metric(baseline.novelty_pct / 100, "ratio"), metric(variant.novelty_pct / 100, "ratio"),
      metric((variant.novelty_pct - baseline.novelty_pct) / 100, "ratio", true)],
    ...comparisonRows([
      ["expected_failures", "Ожидаемые первые отказы"],
      ["failure_rate", "Заявки из-за отказов, за раб. день"],
      ["arrival_rate", "Всего заявок, за раб. день"],
      ["repair_mean_wait", "Среднее ожидание ремонта, раб. дн."],
      ["capex", "Капитальные затраты, ₽"],
    ], result.comparison),
  ];
  return <>
    <ResultsTable id="modernization-metrics" label="Сравнение модернизации"
      headers={["Показатель", "Сохранение", "Замена", "Изменение"]} rows={rows} />
    <p className="lab-details">Эффект по энергопотреблению и окупаемость доступны при подключении модели потребления. В этом сравнении используется полная стоимость замены.</p>
  </>;
}

type QueueMetric = "rho" | "mean_wait";
type CustomerQueue = { status: string; hours_per_workday: number; metrics: Record<QueueMetric, Value> };
type Cascade = {
  closed: string[];
  visits: Record<string, number>;
  lost_or_deferred: number;
  transfers: { from: string; to: string; visits: number }[];
};
type ClosureSide = {
  state: { data: { offices: Record<string, { operators: number; service_per_hour: number }> } };
  offices: Record<string, { customer_queue: CustomerQueue }>;
  cascade: Cascade;
};
type ClosureResult = ScenarioResult & { baseline: ClosureSide; variant: ClosureSide; scope_metadata?: {start: string; end_exclusive: string} };

function closureQueue(queue: CustomerQueue, key: QueueMetric) {
  if (queue.status === "unavailable") return "закрыто";
  const value = queue.metrics[key].value;
  if (value === null) return "н/д (перегрузка)";
  return key === "rho" ? metric(value, "ratio") : oneDecimal.format(value * queue.hours_per_workday * 60);
}

function renderClosure({ baseline, variant, scope_metadata }: ClosureResult) {
  const cascade = variant.cascade;
  const period = scope_metadata ? "за период" : "за год";
  const rows: Row[] = Object.entries(baseline.state.data.offices).map(([id, office]) => [
    `ОПС ${id}`,
    oneDecimal.format(baseline.cascade.visits[id]),
    oneDecimal.format(cascade.visits[id]),
    oneDecimal.format(office.operators * office.service_per_hour),
    closureQueue(baseline.offices[id].customer_queue, "rho"),
    closureQueue(variant.offices[id].customer_queue, "rho"),
    closureQueue(baseline.offices[id].customer_queue, "mean_wait"),
    closureQueue(variant.offices[id].customer_queue, "mean_wait"),
  ]);
  return <>
    <p id="closure-summary">
      Закрыто ОПС {cascade.closed.join(", ")}. Потеряно или отложено по заданным долям · {oneDecimal.format(cascade.lost_or_deferred)} посещений {period}.
    </p>
    <p className="lab-details">{scope_metadata && `Местные даты ${displayCalendarDate(scope_metadata.start)} — ${displayCalendarDate(scope_metadata.end_exclusive)}, конец исключается. `}Модель M/M/c усредняет поток за часы работы. При загрузке от 100% очередь неустойчива, и стационарная оценка ожидания недоступна.</p>
    <ResultsTable id="closure-offices" label="Спрос и очередь по отделениям"
      headers={["ОПС", `Спрос в базе, посещений ${period}`, `Спрос в сценарии, посещений ${period}`,
        "Мощность открытого ОПС, посещений/час", "Загрузка базы", "Загрузка сценария", "Ожидание базы, мин", "Ожидание сценария, мин"]}
      rows={rows} />
    <h3 className="lab-subheading">Переводы спроса</h3>
    <p id="closure-transfers">
      {cascade.transfers.length
        ? cascade.transfers.map((flow) => `${flow.from} → ${flow.to} · ${oneDecimal.format(flow.visits)} посещений ${period}`).join(", ")
        : "Нет доступных переводов."}
    </p>
  </>;
}

type Job = {
  id: string; office_id: string; crew_id: string | null;
  arrival: number; dispatched: number | null; onsite: number | null; completed: number | null;
};
type CrisisEvents = {
  jobs: Job[];
  unfinished: unknown[];
  sla: { breach_fraction_lower: number | null; breach_fraction_upper: number | null };
};
type CrisisResult = ScenarioResult & { baseline: { events: CrisisEvents }; variant: { events: CrisisEvents } };

function crisisTimeline(job: Job | undefined) {
  if (!job) return "н/д";
  const hour = (value: number | null) => `${metric(value, "hour")} ч`;
  const parts = [`поступление ${hour(job.arrival)}`];
  if (job.dispatched != null) parts.push(`${job.crew_id}: выезд ${hour(job.dispatched)}`, `прибытие ${hour(job.onsite)}`);
  if (job.completed != null) parts.push(`завершение ${hour(job.completed)}`);
  else parts.push(job.dispatched == null ? "ожидает на горизонте" : "не завершена на горизонте");
  return parts.join("; ");
}

function renderCrisis(result: CrisisResult) {
  const { events: base } = result.baseline;
  const { events: variant } = result.variant;
  const range = ({ sla }: CrisisEvents) =>
    `${metric(sla.breach_fraction_lower, "probability")} – ${metric(sla.breach_fraction_upper, "probability")}`;
  const rows: Row[] = [
    ...comparisonRows([
      ["events_loss_rub", "Потери открытых заявок, ₽"],
      ["events_mean_queue_jobs", "Средняя очередь, заявок"],
      ["events_mean_wait_hours", "Среднее ожидание назначенных, ч"],
      ["events_mean_restoration_hours", "Среднее восстановление завершённых, ч"],
    ], result.comparison),
    ["Доля нарушений SLA, диапазон", range(base), range(variant), "—"],
    ["Незавершённые заявки", base.unfinished.length, variant.unfinished.length,
      metric(variant.unfinished.length - base.unfinished.length, "jobs", true)],
  ];
  const byId = new Map(variant.jobs.map((job) => [job.id, job]));
  const jobs: Row[] = base.jobs.map((job) =>
    [`${job.id} · ${job.office_id}`, crisisTimeline(job), crisisTimeline(byId.get(job.id))]);
  return <>
    <ResultsTable id="crisis-metrics" label="Сравнение аварийных сценариев"
      headers={["Показатель", "База", "Вариант", "Изменение"]} rows={rows} />
    <p className="lab-details">SLA — полное восстановление за 24 часа, включая ожидание, поездку и ремонт. Интервал доли нарушений учитывает незавершённые заявки, по которым срок ещё не истёк. Среднее ожидание относится только к назначенным заявкам, среднее восстановление — к завершённым. Это модельные оценки, а не прогноз фактических потерь.</p>
    <h3>Ход работ</h3>
    <ResultsTable id="crisis-jobs" label="Ход аварийных работ" headers={["Заявка", "База", "Вариант"]} rows={jobs} />
    <p className="lab-details">Время указано в часах от начала сценария. Незавершённые работы учитываются на границе горизонта; время прибытия и завершения показывается, если оно известно движку.</p>
  </>;
}

type Distribution = {
  count: number;
  mean: number | null;
  median: number | null;
  p95: number | null;
  p99: number | null;
  min: number | null;
  max: number | null;
  exceedance?: { count: number; denominator: number; frequency: number | null } | null;
};
type MonteCarloResult = Snapshot & {
  seed: number;
  n: number;
  completed_pairs: number;
  metrics: Record<"restoration" | "loss", Record<"baseline" | "variant" | "delta", Distribution>>;
};

function describeMonteCarlo(result: MonteCarloResult) {
  return `Снимок ${result.snapshot_id}/${result.snapshot_version} · Модели ${Object.values(result.versions).join(", ")} · Seed ${result.seed}`;
}

function renderMonteCarlo(result: MonteCarloResult) {
  const measures = [["restoration", "Восстановление, ч", "hour"], ["loss", "Потери, ₽", "RUB"]] as const;
  const sides = [["baseline", "база"], ["variant", "вариант"], ["delta", "дельта"]] as const;
  const rows: Row[] = measures.flatMap(([key, label, unit]) => sides.map(([side, title]): Row => {
    const summary = result.metrics[key][side];
    const format = (value: number | null) => metric(value, unit, side === "delta");
    const { exceedance } = summary;
    const frequency = exceedance
      ? `${exceedance.count}/${exceedance.denominator} (${metric(exceedance.frequency, "probability")})`
      : "—";
    return [`${label} · ${title}`, summary.count, format(summary.mean), format(summary.median),
      format(summary.p95), format(summary.p99), `${format(summary.min)} – ${format(summary.max)}`, frequency];
  }));
  return <>
    <p id="monte-carlo-summary">Завершено {result.completed_pairs} из {result.n} пар.</p>
    <p className="lab-details">Частоты относятся к заданной модели. Превышение считается при значении строго выше порога. При 1000 парах p99 зависит примерно от 10 наибольших значений. Дельта рассчитывается для каждой пары как вариант минус база.</p>
    <ResultsTable id="monte-carlo-rows" label="Время восстановления и потери по сценариям"
      headers={["Показатель", "Число пар", "Среднее", "p50", "p95", "p99", "Диапазон", "Превышение порога"]} rows={rows} />
  </>;
}

const pages = {
  "modernization": <Scenario {...modernization} />,
  "closure": <Scenario {...closure} />,
  "crisis": <Scenario {...crisis} />,
  "monte-carlo": <Scenario {...monteCarlo} />,
};
const slug = location.pathname.split("/").filter(Boolean).at(-1) ?? "";
const root = createRoot(document.getElementById("root")!);
if (Object.hasOwn(pages, slug)) {
  const page = pages[slug as ScenarioName];
  document.title = `${page.props.title} · Post Energy Intelligence`;
  flushSync(() => root.render(page));
} else {
  root.render(<main><p>Сценарий не найден.</p><a href="/simulation">К лаборатории сценариев</a></main>);
}
