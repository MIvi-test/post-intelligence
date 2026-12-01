import { useEffect, useRef, useState, type FormEvent } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { init } from "./charts";
import "./simulation-overview.css";

type Metric = {
  baseline: { value: number | null };
  variant: { value: number | null };
  delta: number | null;
  unit: string;
};
type Asset = { id: string; office_id: string; age_years: number };
type Risk = { id: string; probability: number };
type Option = {
  crews: number;
  feasible: boolean;
  staffing_cost: number;
  delay_cost: number;
  total_cost: number;
  queue: { wait_breach: number };
};
type Result = {
  scope?: {region_id?: string; group_id?: string; office_ids: string[]; as_of: string};
  snapshot_id: string;
  snapshot_version: string | number;
  versions: Record<string, string>;
  horizon: { working_days: number };
  comparison: Record<string, Metric>;
  baseline: {
    analytical: { risks: Risk[] };
    state: { inputs: { assets: Asset[] } };
  };
  variant: {
    analytical: {
      queue: { stable: boolean };
      best_crews: number | null;
      options: Option[];
      risks: Risk[];
    };
    state: { inputs: { assets: Asset[] } };
  };
};
const staffingLabels = [
  ["crews", "Бригады"],
  ["repair_rho", "Загрузка бригад"],
  ["repair_mean_wait", "Среднее ожидание, раб. дн."],
  ["repair_mean_system", "Ожидание и ремонт, раб. дн."],
  ["repair_lq", "Средняя длина очереди, заявок"],
  ["repair_p_wait", "Вероятность ожидания"],
  ["repair_wait_breach", "Вероятность ожидания дольше 1 раб. дня"],
  ["repair_wait_quantile", "95-й процентиль ожидания, раб. дн."],
  ["staffing_cost", "Стоимость бригад, ₽/раб. день"],
  ["repair_delay_cost", "Потери от ожидания, ₽/раб. день"],
  ["repair_total_cost", "Полные затраты, ₽/раб. день"],
];
const agingLabels = [
  ["expected_failures", "Ожидаемые первые отказы за год"],
  ["failure_rate", "Заявки из-за отказов, за раб. день"],
  ["arrival_rate", "Всего заявок, за раб. день"],
  ["repair_mean_wait", "Среднее ожидание ремонта, раб. дн."],
];

function format(value: number | null | undefined, unit = "", delta = false) {
  if (value == null) return "н/д";
  const percent = unit === "ratio" || unit === "probability";
  const text = new Intl.NumberFormat("ru-RU", {
    maximumFractionDigits: 2,
    signDisplay: delta ? "exceptZero" : "auto",
  }).format(percent ? value * 100 : value);
  return percent ? `${text} ${delta ? "п. п." : "%"}` : text;
}
function StaffingCost({
  options,
  best,
  theme,
}: {
  options: Option[];
  best?: number | null;
  theme: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!host.current) return;
    const chart = init(
      host.current,
      document.documentElement.dataset.theme === "dark" ? "dark" : undefined,
    );
    chart.setOption({
      backgroundColor: "transparent",
      color: ["#8060bc", "#df7540"],
      grid: { left: 88, right: 24, top: 8, bottom: 36 },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        valueFormatter: (value: number) => format(value) + " ₽",
      },
      xAxis: { type: "value" },
      yAxis: {
        type: "category",
        inverse: true,
        data: options.map(
          (item) => item.crews + " бриг." + (item.crews === best ? " ★" : ""),
        ),
      },
      series: [
        {
          name: "Стоимость бригад",
          type: "bar",
          stack: "total",
          data: options.map((item) => item.staffing_cost),
        },
        {
          name: "Потери от ожидания",
          type: "bar",
          stack: "total",
          data: options.map((item) => item.delay_cost),
        },
      ],
    });
    const resize = new ResizeObserver(() => chart.resize());
    resize.observe(host.current);
    return () => {
      resize.disconnect();
      chart.dispose();
    };
  }, [options, best, theme]);
  return (
    <div className="cost-chart">
      <h3>Структура полных затрат по вариантам (₽/раб. день)</h3>
      <p>
        Стоимость бригад и потери от ожидания. Звёздочкой отмечен вариант с
        минимальными затратами.
      </p>
      <div
        ref={host}
        role="img"
        aria-label="Структура затрат по числу бригад"
        style={{ height: Math.max(180, options.length * 30 + 48) }}
      />
    </div>
  );
}

function Comparison({
  result,
  labels,
}: {
  result: Result;
  labels: string[][];
}) {
  return (
    <div className="table-wrap lab-table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Показатель</th>
            <th>База</th>
            <th>Сценарий</th>
            <th>Изменение</th>
          </tr>
        </thead>
        <tbody>
          {labels.map(([key, label]) => {
            const item = result.comparison[key];
            return (
              <tr key={key}>
                <th scope="row">{label}</th>
                <td>{format(item?.baseline.value, item?.unit)}</td>
                <td>{format(item?.variant.value, item?.unit)}</td>
                <td>{format(item?.delta, item?.unit, true)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
function exportResult(result: Result, name: string) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = `pei-${name}-simulation.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function describe(result: Result) {
  return `Снимок ${result.snapshot_id}/${result.snapshot_version} · ${result.horizon.working_days} рабочих дней · Модели ${Object.values(result.versions).join(", ")}`;
}
const scenarios = [
  { title: "Бригады и старение", question: "Хватит ли ремонтных бригад?", when: "Сравните затраты на бригады и ожидание при планировании нагрузки.", inputs: "Число бригад (например, 3), заявки за рабочий день (например, 10), дополнительные годы возраста (например, 5).", output: "Загрузка, ожидание, варианты затрат и прогноз первых отказов.", limit: "Учебная модель не заменяет фактические графики и маршруты; среднее ожидание не гарантирует срок.", href: "#staffing" },
  { title: "Прогноз по ОПС", question: "Где вероятнее откажет оборудование?", when: "Выберите отделение для планирования замены.", inputs: "Отделение, дата среза и, при необходимости, позиция для замены и её дата.", output: "Риск первого отказа по позициям за год и сравнение с заменой.", limit: "Риск — не гарантия отказа; параметры надёжности условные.", href: "/simulation/office" },
  { title: "Модернизация", question: "Как замена влияет на риск?", when: "Сравните сохранение оборудования с заменой.", inputs: "Дата замены (например, 02.07.2026) и стоимость, ₽ (например, 500 000); можно выбрать область и позицию.", output: "Риск, ожидаемые отказы и стоимость замены.", limit: "Расчёт потребления и окупаемости в этом сценарии не подключён.", href: "/simulation/modernization" },
  { title: "Закрытие ОПС", question: "Что будет при недоступности отделения?", when: "Оцените перераспределение посетителей до решения о закрытии.", inputs: "Отделение, период и доступные соседние отделения; в учебном примере заданы исходные значения.", output: "Переведённые и отложенные посещения, загрузка и ожидание.", limit: "Результат зависит от заданных долей перехода и доступной мощности.", href: "/simulation/closure" },
  { title: "Региональная авария", question: "Как повлияет срок поставки при одновременных отказах?", when: "Сравните варианты восстановления при аварии.", inputs: "Время поставки от начала аварии, ч (например, 4); при выборе области — дата события.", output: "Очередь, сроки восстановления, модельные потери и незавершённые заявки.", limit: "Горизонт и бригады задаёт модель; результат не является распоряжением диспетчеру.", href: "/simulation/crisis" },
  { title: "Монте-Карло", question: "Насколько неопределён результат?", when: "Оцените диапазон исходов аварийного сценария.", inputs: "Число прогонов и пороги времени, ч, и потерь, ₽; доступны исходные значения примера.", output: "Медиана, p95 и частота превышения порогов.", limit: "Частоты относятся к заданной модели и не предсказывают точное будущее.", href: "/simulation/monte-carlo" },
  { title: "Маршрут бригады", question: "Как быстрее устранить дорогие проблемы?", when: "Сравните порядок выездов с учётом времени и потерь.", inputs: "Выезды, старт и потери в час; можно использовать демонстрационный пример.", output: "Два маршрута и сравнение модельных затрат.", limit: "Условная и дорожная геометрия имеют разные допущения.", href: "/navigation" },
];

function ScenarioOverview() {
  return <section id="overview" className="scenario-overview" aria-labelledby="scenario-overview-title">
    <div className="scenario-overview-heading"><div><h2 id="scenario-overview-title">Обзор сценариев</h2><p>Выберите вопрос, затем откройте расчёт. Предзаполненные значения — учебные; для отдельных сценариев нужно выбрать отделение или область.</p></div><a className="button button-subtle" href="/simulation/history">История расчётов</a></div>
    <div className="scenario-grid">{scenarios.map((scenario) => <article className="card scenario-card" key={scenario.title}>
      <h3>{scenario.title}</h3><p className="scenario-question">{scenario.question}</p><p>{scenario.when}</p>
      <dl><div><dt>Что указать</dt><dd>{scenario.inputs}</dd></div><div><dt>Что получится</dt><dd>{scenario.output}</dd></div><div><dt>Ограничения</dt><dd>{scenario.limit}</dd></div></dl>
      <a className="button button-subtle" href={scenario.href}>Открыть сценарий <span className="visually-hidden">{scenario.title}</span></a>
    </article>)}</div>
  </section>;
}
function Lab() {
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem("pei-theme") || "system";
    } catch {
      return "system";
    }
  });
  const [crews, setCrews] = useState(
    () => new URLSearchParams(location.search).get("crews") || "3",
  );
  const [arrival, setArrival] = useState(
    () => new URLSearchParams(location.search).get("arrival_rate") || "",
  );
  const [budget, setBudget] = useState("");
  const [sla, setSla] = useState("");
  const [years, setYears] = useState("5");
  const [scopeOffices, setScopeOffices] = useState<{id: string; region_id: string; group_id?: string}[]>([]);
  const [scopeRegion, setScopeRegion] = useState("");
  const [scopeGroup, setScopeGroup] = useState("");
  const [staffRegion, setStaffRegion] = useState("");
  const [staffGroup, setStaffGroup] = useState("");
  useEffect(() => {
    fetch("/api/demo/simulation/office/options").then(r => {
      if (!r.ok) throw new Error("options");
      return r.json();
    }).then(data => setScopeOffices(data.offices)).catch(() => setScopeOffices([]));
  }, []);
  const [staffing, setStaffing] = useState<Result | null>(null);
  const [aging, setAging] = useState<Result | null>(null);
  const [staffStatus, setStaffStatus] = useState("Ещё не запускалось");
  const [agingStatus, setAgingStatus] = useState("Ещё не запускалось");
  const [staffBusy, setStaffBusy] = useState(false);
  const [agingBusy, setAgingBusy] = useState(false);
  useEffect(() => {
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (system.matches ? "dark" : "light") : theme;
    };
    apply();
    system.addEventListener("change", apply);
    return () => system.removeEventListener("change", apply);
  }, [theme]);
  async function run(
    event: FormEvent<HTMLFormElement>,
    kind: "staffing" | "aging",
  ) {
    event.preventDefault();
    const isStaff = kind === "staffing";
    const setBusy = isStaff ? setStaffBusy : setAgingBusy;
    const setStatus = isStaff ? setStaffStatus : setAgingStatus;
    const setResult = isStaff ? setStaffing : setAging;
    const body: Record<string, number | object> = isStaff
      ? { crews: Number(crews) }
      : { extra_years: Number(years) };
    if (isStaff && (staffRegion || staffGroup)) body.scope = { ...(staffRegion ? {region_id: staffRegion} : {}), ...(staffGroup ? {group_id: staffGroup} : {}) };
    if (!isStaff && (scopeRegion || scopeGroup)) body.scope = { ...(scopeRegion ? {region_id: scopeRegion} : {}), ...(scopeGroup ? {group_id: scopeGroup} : {}) };
    if (isStaff && arrival !== "") body.arrival_rate = Number(arrival);
    if (isStaff && budget !== "") body.budget = Number(budget);
    if (isStaff && sla !== "") body.max_wait_breach = Number(sla) / 100;
    setBusy(true);
    setStatus("Идёт расчёт…");
    setResult(null);
    try {
      const response = await fetch(
        isStaff ? "/api/demo/simulation" : "/api/demo/simulation/aging",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      const payload: unknown = await response.json();
      if (!response.ok)
        throw new Error(
          typeof payload === "object" &&
            payload !== null &&
            "error" in payload &&
            typeof payload.error === "string"
            ? payload.error
            : "Расчёт завершился ошибкой.",
        );
      setResult(payload as Result);
      setStatus("Расчёт завершён.");
    } catch (error) {
      setStatus(
        error instanceof Error
          ? error.message
          : "Не удалось получить результат. Повторите расчёт.",
      );
    } finally {
      setBusy(false);
    }
  }
  const options =
    staffing?.variant.analytical.options.filter((option) => option.feasible) ||
    [];
  const best = staffing?.variant.analytical.best_crews;
  const before = new Map(
    aging?.baseline.analytical.risks.map((risk) => [risk.id, risk.probability]),
  );
  const after = new Map(
    aging?.variant.analytical.risks.map((risk) => [risk.id, risk.probability]),
  );
  const ages = new Map(
    aging?.variant.state.inputs.assets.map((asset) => [
      asset.id,
      asset.age_years,
    ]),
  );
  return (
    <>
      <a className="skip-link" href="#main">
        К основному содержанию
      </a>
      <aside className="rail">
        <div className="identity">
          <div className="identity-mark" aria-hidden="true">
            <span></span>
            <span></span>
            <span></span>
          </div>
          <div>
            <strong>Post Energy Intelligence</strong>
            <span>Управление эффективностью почтовой сети</span>
          </div>
        </div>
        <nav className="rail-nav" aria-label="Разделы">
          <a href="/">Обзор</a>
          <a href="/registry">Реестр ОПС</a>
          <a href="/operations">Календарь работ</a>
          <a href="/simulation" className="rail-current" aria-current="page">
            Симуляция
          </a>
        </nav>
      </aside>
      <main id="main">
        <header className="topbar">
          <div className="topbar-location">
            <span>Управление эффективностью почтовой сети</span>
            <span aria-hidden="true">/</span>
            <strong>Симуляция</strong>
          </div>
          <label className="theme-picker">
            Тема{" "}
            <select
              value={theme}
              onChange={(event) => {
                const value = event.target.value;
                setTheme(value);
                try {
                  localStorage.setItem("pei-theme", value);
                } catch {
                  /* Storage is optional. */
                }
              }}
            >
              <option value="system">Системная</option>
              <option value="light">Светлая</option>
              <option value="dark">Тёмная</option>
            </select>
          </label>
        </header>
        <div className="content">
          <section className="page-header">
            <div>
              <h1>Лаборатория сценариев</h1>
              <p>Оцените ремонтную нагрузку и риск отказов оборудования.</p>
            </div>
            <span className="source-pill">
              <span aria-hidden="true"></span>Синтетические данные
            </span>
          </section>
          <nav className="lab-nav" aria-label="Сценарии">
            {[
              ["#overview", "Обзор сценариев"],
              ["/simulation/office", "Прогноз по ОПС"],
              ["/simulation/history", "История расчётов"],
              ["/infrastructure-map", "Карта ОПС"],
              ["/savings-portfolio", "Портфель экономии"],
              ["#staffing", "Число бригад"],
              ["#aging", "Старение оборудования"],
              ["/simulation/modernization", "Модернизация оборудования"],
              ["/simulation/closure", "Закрытие ОПС"],
              ["/simulation/monte-carlo", "Монте‑Карло"],
              ["/simulation/crisis", "Кризисный расчёт"],
              ["/navigation", "Кризисный навигатор"],
            ].map(([href, label]) => (
              <a key={href} className="button button-subtle" href={href}>
                {label}
              </a>
            ))}
          </nav>
          <ScenarioOverview />
          <section id="staffing" className="card lab-card">
            <h2>Численность ремонтных бригад</h2>
            <p className="lab-details">
              База — 4 бригады. В модели поступает 10 заявок за рабочий день,
              одна бригада обслуживает в среднем 4 заявки за рабочий день.
            </p>
            <form
              className="lab-form"
              onSubmit={(event) => void run(event, "staffing")}
            >
              <label className="field">Область
                <select disabled={staffBusy} value={staffRegion} onChange={event => { setStaffRegion(event.target.value); setStaffGroup(""); setStaffing(null); }}>
                  <option value="">{staffGroup ? "Все области выбранной группы" : "Учебный пример (без области)"}</option>
                  {[...new Set(scopeOffices.map(office => office.region_id))].sort().map(region => <option key={region} value={region}>{region}</option>)}
                </select>
              </label>
              <label className="field">Группа из реестра
                <select disabled={staffBusy} value={staffGroup} onChange={event => { setStaffGroup(event.target.value); setStaffing(null); }}>
                  <option value="">Все группы</option>
                  {[...new Set(scopeOffices.filter(office => !staffRegion || office.region_id === staffRegion).map(office => office.group_id).filter((group): group is string => !!group))].sort().map(group => <option key={group} value={group}>{group}</option>)}
                </select>
              </label>
              {(staffRegion || staffGroup) ? <p>К заданному потоку добавляется прогноз отказов активных архивных позиций выбранных ОПС; параметры бригад условные.</p>
                : <p>Учебный пример: 10 заявок и 4 выполненные работы на бригаду за рабочий день; параметры заданы моделью. Измените поток ниже или выберите область для архивного среза.</p>}
              <label className="field">
                Число бригад в сценарии (1–11)
                <input
                  type="number"
                  min="1"
                  max="11"
                  step="1"
                  required
                  value={crews}
                  onChange={(event) => setCrews(event.target.value)}
                />
              </label>
              <label className="field">
                Поток заявок, заявок/раб. день (0,001–1000; необязательно, пример 10)
                <input
                  type="number"
                  min="0.001"
                  max="1000"
                  step="any"
                  placeholder="10"
                  value={arrival}
                  onChange={(event) => setArrival(event.target.value)}
                />
              </label>
              <label className="field">
                Бюджет на бригады, ₽/раб. день (от 0; необязательно, пример 20 000)
                <input
                  type="number"
                  min="0"
                  step="any"
                  placeholder="20000"
                  value={budget}
                  onChange={(event) => setBudget(event.target.value)}
                />
              </label>
              <label className="field">
                Максимальная вероятность ожидания дольше 1 раб. дня, %
                (0–100; необязательно, пример 10)
                <input
                  type="number"
                  min="0"
                  max="100"
                  step="any"
                  placeholder="10"
                  value={sla}
                  onChange={(event) => setSla(event.target.value)}
                />
              </label>
              <button className="button button-primary" disabled={staffBusy}>
                Сравнить
              </button>
            </form>
            <p className="lab-details">
              Ограничения применяются при подборе в сценарии. Дневной бюджет
              покрывает стоимость работы бригад. Потери от ожидания учитываются
              в полных затратах.
            </p>
            <p className="import-status lab-status" role="status">
              {staffStatus}
            </p>
          </section>
          {staffing && (
            <section className="card lab-card">
              <h2>Результаты сравнения</h2>
              <details className="lab-details"><summary>Как рассчитано</summary>{describe(staffing)}</details>
              {!staffing.scope && <p>Учебный пример: параметры и данные модельные.</p>}
              {staffing.scope && <p>Выбор: {staffing.scope.region_id || "все доступные области"} · {staffing.scope.group_id || "все группы"} · ОПС: {staffing.scope.office_ids.length} · срез {displayCalendarDate(staffing.scope.as_of)}</p>}
              {!staffing.variant.analytical.queue.stable && (
                <p className="notice lab-overload">
                  Бригад не хватает: заявки поступают быстрее, чем выполняются. Увеличьте число бригад или уменьшите поток заявок, чтобы получить оценки ожидания и затрат.
                </p>
              )}
              <Comparison result={staffing} labels={staffingLabels} />
              <h3 className="lab-subheading">
                Допустимые варианты бригад
              </h3>
              {!options.length ? (
                <p>Нет допустимых вариантов при заданных ограничениях.</p>
              ) : (
                <>
                  <StaffingCost options={options} best={best} theme={theme} />
                  <div className="table-wrap lab-table" tabIndex={0}>
                    <table>
                      <thead>
                        <tr>
                          <th>Бригады</th>
                          <th>Стоимость бригад, ₽/раб. день</th>
                          <th>Потери от ожидания, ₽/раб. день</th>
                          <th>Полные затраты, ₽/раб. день</th>
                          <th>Вероятность нарушения SLA</th>
                        </tr>
                      </thead>
                      <tbody>
                        {options.map((option) => (
                          <tr key={option.crews}>
                            <th scope="row">{option.crews}</th>
                            <td>{format(option.staffing_cost)}</td>
                            <td>{format(option.delay_cost)}</td>
                            <td>{format(option.total_cost)}</td>
                            <td>
                              {format(option.queue.wait_breach, "probability")}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
              {best != null && (
                <p>
                  Число бригад с минимальными затратами среди допустимых
                  вариантов — {best}.
                </p>
              )}
              <button
                className="button button-subtle"
                onClick={() => exportResult(staffing, "staffing")}
              >
                Скачать входы и результаты (JSON)
              </button>
            </section>
          )}
          <section id="aging" className="card lab-card">
            <h2>Старение оборудования</h2>
            <p className="lab-details">
              Модель Вейбулла оценивает вероятность первого отказа за один год
              при условии, что актив работает на начало периода. Дополнительные
              годы меняют стартовый возраст активов. Горизонт прогноза остаётся
              равным одному году.
            </p>
            <form
              className="lab-form"
              onSubmit={(event) => void run(event, "aging")}
            >
              <label className="field">Область
                <select disabled={agingBusy} value={scopeRegion} onChange={event => { setScopeRegion(event.target.value); setScopeGroup(""); setAging(null); }}>
                  <option value="">{scopeGroup ? "Все области выбранной группы" : "Учебный пример (без области)"}</option>
                  {[...new Set(scopeOffices.map(office => office.region_id))].sort().map(region => <option key={region} value={region}>{region}</option>)}
                </select>
              </label>
              <label className="field">Группа из реестра
                <select disabled={agingBusy} value={scopeGroup} onChange={event => { setScopeGroup(event.target.value); setAging(null); }}>
                  <option value="">Все группы</option>
                  {[...new Set(scopeOffices.filter(office => !scopeRegion || office.region_id === scopeRegion).map(office => office.group_id).filter((group): group is string => !!group))].sort().map(group => <option key={group} value={group}>{group}</option>)}
                </select>
              </label>
              <p>{scopeRegion || scopeGroup ? "Прогноз использует архивный срез выбранных ОПС; параметры надёжности модельные." : "Учебный пример: используется эталонный набор оборудования и модельные параметры."}</p>
              <label className="field">
                Дополнительный возраст, лет (0–20; пример 5)
                <input
                  type="number"
                  min="0"
                  max="20"
                  step="1"
                  required
                  value={years}
                  onChange={(event) => setYears(event.target.value)}
                />
              </label>
              <button className="button button-primary" disabled={agingBusy}>
                Сравнить риски
              </button>
            </form>
            <p className="import-status lab-status" role="status">
              {agingStatus}
            </p>
          </section>
          {aging && (
            <section className="card lab-card">
              <h2>Прогноз отказов на год</h2>
              <details className="lab-details"><summary>Как рассчитано</summary>{describe(aging)}</details>
              {!aging.scope && <p>Учебный пример: параметры и данные модельные.</p>}
              {aging.scope && <p>Выбор: {aging.scope.region_id || "все доступные области"} · {aging.scope.group_id || "все группы"} · ОПС: {aging.scope.office_ids.length} · срез {displayCalendarDate(aging.scope.as_of)}</p>}
              <Comparison result={aging} labels={agingLabels} />
              <div className="table-wrap lab-table" tabIndex={0}>
                <table>
                  <thead>
                    <tr>
                      <th>Актив и ОПС</th>
                      <th>Возраст, лет (база → сценарий)</th>
                      <th>Риск в базе</th>
                      <th>Риск в сценарии</th>
                      <th>Изменение</th>
                    </tr>
                  </thead>
                  <tbody>
                    {aging.baseline.state.inputs.assets.map((asset) => {
                      const a = before.get(asset.id);
                      const b = after.get(asset.id);
                      return (
                        <tr key={asset.id}>
                          <th scope="row">
                            {asset.id} · {asset.office_id}
                          </th>
                          <td>
                            {asset.age_years} → {ages.get(asset.id)}
                          </td>
                          <td>{format(a, "probability")}</td>
                          <td>{format(b, "probability")}</td>
                          <td>
                            {format(
                              a == null || b == null ? null : b - a,
                              "probability",
                              true,
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <button
                className="button button-subtle"
                onClick={() => exportResult(aging, "aging")}
              >
                Скачать входы и результаты (JSON)
              </button>
            </section>
          )}
        </div>
      </main>
    </>
  );
}
const root = document.getElementById("root");
if (root) flushSync(() => createRoot(root).render(<Lab />));
