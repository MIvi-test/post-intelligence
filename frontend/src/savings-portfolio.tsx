import { useEffect, useRef, useState, type FormEvent } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { PortfolioImport } from "./portfolio-import";

type Value = string | number | null;
type Candidate = {
  id: string;
  title: string;
  office_id: string;
  resource: string;
  capex_rub: Value;
  annual_net_savings_rub: Value;
  required?: boolean;
  mandatory?: boolean;
};
type Evidence = {
  id: string;
  title: string;
  office_id: string;
  period_start: string;
  period_end: string;
  expected_kwh: Value;
  paired_kwh: Value;
  paired_rub: Value;
  covered_days: Value;
  total_days: Value;
  capex_rub: Value;
  origin: string;
};
type Options = {
  dataset_id: string;
  offices: {id: string; name: string; code: string; region_id: string; group_id?: string | null; resources: string[]}[];
  candidates: Candidate[];
  evidence: Evidence[];
};
type Result = {
  status: string;
  mode: string;
  model_version: string;
  checked_combinations: number | null;
  optimization?: { optimal: boolean; upper_bound_rub: Value; solver_seconds: number } | null;
  budget_rub: Value;
  horizon_months: number;
  capex_rub: Value;
  remaining_budget_rub: Value;
  annual_net_savings_rub: Value;
  horizon_net_effect_rub: Value;
  payback_months: Value;
  selected: Candidate[];
  excluded: { id: string; title: string; office_id: string; reason: string }[];
  warnings: string[];
};
const resources: Record<string, string> = {
  electricity: "Электроэнергия",
  heat: "Тепло",
  water: "Вода",
};
// Preserve decimal strings from the API; never round them through a JS number.
function display(value: Value | undefined) {
  if (value == null) return "н/д";
  const source = String(value);
  if (!/^-?\d+(\.\d+)?$/.test(source)) return source;
  const [whole, fraction] = source.split(".");
  return (
    whole.replace(/\B(?=(\d{3})+(?!\d))/g, " ") +
    (fraction ? `,${fraction}` : "")
  );
}
function displayPayback(value: Value | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "Нет оценки";
  return new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(Number(value));
}
function CashFlow({ result }: { result: Result }) {
  if (result.status === "infeasible" || result.capex_rub == null || result.annual_net_savings_rub == null) return null;
  const capex = Number(result.capex_rub);
  const annual = Number(result.annual_net_savings_rub);
  const months = result.horizon_months;
  if (!Number.isFinite(capex) || !Number.isFinite(annual) || !Number.isInteger(months) || months < 1 || months > 60) return null;
  const values = Array.from({ length: months + 1 }, (_, month) => annual * month / 12 - capex);
  const low = Math.min(0, ...values), high = Math.max(0, ...values);
  const span = high - low || 1;
  const x = (month: number) => 70 + month * 650 / months;
  const y = (value: number) => 175 - (value - low) / span * 135;
  const money = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
  return <section aria-labelledby="portfolio-cashflow-title">
    <h3 id="portfolio-cashflow-title">Расчётный денежный поток</h3>
    <p className="lab-details">Вложения учтены в начале, годовая чистая экономия распределена равномерно по месяцам. Это оценка без сезонности и дисконтирования.</p>
    <svg className="portfolio-cashflow" viewBox="0 0 760 220" role="img" aria-labelledby="cashflow-svg-title cashflow-svg-description">
      <title id="cashflow-svg-title">Накопленный эффект за {months} мес.</title>
      <desc id="cashflow-svg-description">Начало: {money.format(values[0])} рублей, конец: {money.format(values[months])} рублей. Значения по месяцам доступны в таблице ниже.</desc>
      <line x1="70" x2="720" y1={y(0)} y2={y(0)} stroke="var(--muted)" strokeDasharray="4 4" />
      <polyline fill="none" stroke="var(--purple)" strokeWidth="3" points={values.map((value, month) => `${x(month)},${y(value)}`).join(" ")} />
      <text x="64" y={y(0) - 5} textAnchor="end">0 ₽</text>
      <text x="70" y="205">Начало</text>
      <text x="720" y="205" textAnchor="end">{months} мес.</text>
    </svg>
    <details><summary>Значения по месяцам</summary><div className="table-wrap"><table>
      <thead><tr><th scope="col">Месяц</th><th scope="col">Накопленный эффект, ₽</th></tr></thead>
      <tbody>{values.map((value, month) => <tr key={month}><th scope="row">{month}</th><td>{money.format(value)}</td></tr>)}</tbody>
    </table></div></details>
  </section>;
}
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
  return data as T;
}
const scenario = new URLSearchParams(location.search);
const MAX_SELECTED = 200;

function App() {
  const [options, setOptions] = useState<Options>();
  const [budget, setBudget] = useState(
    () => scenario.get("budget_rub") || "60000",
  );
  const [months, setMonths] = useState(
    () => scenario.get("horizon_months") || "12",
  );
  const [mode, setMode] = useState("optimize");
  const [included, setIncluded] = useState<string[]>([]);
  const [required, setRequired] = useState<string[]>([]);
  const [catalogSearch, setCatalogSearch] = useState("");
  const [catalogResource, setCatalogResource] = useState("");
  const [catalogSort, setCatalogSort] = useState("name");
  const [catalogPage, setCatalogPage] = useState(0);
  const [createDirty, setCreateDirty] = useState(false);
  const [createError, setCreateError] = useState("");
  const createDialog = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<Result>();
  const [status, setStatus] = useState("Загружается каталог мероприятий…");
  const [busy, setBusy] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [refreshingCatalog, setRefreshingCatalog] = useState(false);
  const catalogVersion = useRef(0);
  const officeNames = new Map(options?.offices.map((office) => [office.id, `${office.name} ${office.code}`]) ?? []);
  const search = catalogSearch.trim().toLocaleLowerCase("ru-RU");
  const visibleCandidates = options?.candidates.filter((item) =>
    (!catalogResource || item.resource === catalogResource) &&
    (!search || `${item.title} ${item.office_id} ${officeNames.get(item.office_id) ?? ""}`.toLocaleLowerCase("ru-RU").includes(search)),
  ).sort((a, b) => {
    function sortValue(item: Candidate): number | null {
      const capex = item.capex_rub == null ? NaN : Number(item.capex_rub);
      const annual = item.annual_net_savings_rub == null ? NaN : Number(item.annual_net_savings_rub);
      const value = catalogSort === "capex" ? capex : catalogSort === "savings" ? annual : annual > 0 ? capex * 12 / annual : NaN;
      return Number.isFinite(value) ? value : null;
    }
    if (catalogSort !== "name") {
      const left = sortValue(a), right = sortValue(b);
      if (left === null || right === null) {
        if (left !== right) return left === null ? 1 : -1;
      } else if (left !== right) return catalogSort === "savings" ? right - left : left - right;
    }
    return a.title.localeCompare(b.title, "ru") || a.id.localeCompare(b.id);
  }) ?? [];
  const pageSize = 25;
  const pageCount = Math.max(1, Math.ceil(visibleCandidates.length / pageSize));
  const page = Math.min(catalogPage, pageCount - 1);
  const pageCandidates = visibleCandidates.slice(page * pageSize, (page + 1) * pageSize);
  useEffect(() => { setCatalogPage(0); }, [catalogSearch, catalogResource, catalogSort]);

  function closeCreate() {
    if (busy) return;
    if (createDirty && !window.confirm("Отменить несохранённые изменения?")) return;
    createDialog.current?.querySelector("form")?.reset();
    createDialog.current?.close();
    setCreateDirty(false);
    setCreateError("");
  }
  useEffect(() => {
    const controller = new AbortController();
    request<Options>("/api/demo/savings-portfolio/options", {
      signal: controller.signal,
    })
      .then((data) => {
        setOptions(data);
        const linkedOffice = scenario.get("office_id");
        const regions = scenario.getAll("region");
        const group = scenario.get("group");
        const resource = scenario.get("resource");
        const scope = new Set(data.offices.filter((office) =>
          (!linkedOffice || office.id === linkedOffice) &&
          (!regions.length || regions.includes(office.region_id)) &&
          (!group || office.group_id === group),
        ).map((office) => office.id));
        const scopedCandidates = data.candidates.filter((item) => scope.has(item.office_id) && (!resource || item.resource === resource));
        setIncluded(
          scopedCandidates.slice(0, MAX_SELECTED).map((item) => item.id),
        );
        setStatus(`Каталог загружен · Набор данных ${data.dataset_id}${scopedCandidates.length > 200 ? ` · Для расчёта выбраны первые 200 из ${scopedCandidates.length} мероприятий; уточните выбор.` : ""}`);
      })
      .catch((error) => {
        if (!controller.signal.aborted) {
          setLoadFailed(true);
          setStatus(
            error.message ||
              "Не удалось загрузить каталог мероприятий. Обновите страницу.",
          );
        }
      });
    return () => controller.abort();
  }, []);
  function changed() {
    if (result) {
      setResult(undefined);
      setStatus("Параметры изменились. Запустите новый расчёт.");
    }
  }
  function include(id: string, checked: boolean) {
    changed();
    setIncluded((current) =>
      checked ? [...current, id] : current.filter((item) => item !== id),
    );
    if (!checked)
      setRequired((current) => current.filter((item) => item !== id));
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    const version = catalogVersion.current;
    setBusy(true);
    setResult(undefined);
    setStatus("Идёт расчёт…");
    try {
      const data = await request<Result>("/api/demo/savings-portfolio", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          budget_rub: budget,
          horizon_months: Number(months),
          mode,
          candidate_ids: included,
          required_ids: required,
        }),
      });
      if (version === catalogVersion.current) {
        setResult(data);
        setStatus("Расчёт завершён.");
      }
    } catch (error) {
      if (version === catalogVersion.current) setStatus(
        error instanceof Error
          ? error.message
          : "Не удалось получить результат.",
      );
    } finally {
      setBusy(false);
    }
  }
  function download() {
    if (!result) return;
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "pei-portfolio-simulation.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const metrics: [string, Value][] = result
    ? [
        ["Бюджет, ₽", result.budget_rub],
        ["Горизонт, мес.", result.horizon_months],
        ["Вложения, ₽", result.capex_rub],
        ["Остаток бюджета, ₽", result.remaining_budget_rub],
        ["Чистая экономия, ₽/год", result.annual_net_savings_rub],
        [
          "Чистый эффект за горизонт с учётом вложений, ₽",
          result.horizon_net_effect_rub,
        ],
        ["Простая окупаемость, мес.", result.payback_months],
      ]
    : [];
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
          <a href="/simulation">Симуляция</a>
          <a
            href="/savings-portfolio"
            className="rail-current"
            aria-current="page"
          >
            Портфель экономии
          </a>
        </nav>
      </aside>
      <main id="main">
        <header className="topbar">
          <div className="topbar-location">
            <strong>Портфель экономии</strong>
          </div>
          <label className="theme-picker">
            Тема{" "}
            <select data-theme-picker>
              <option value="system">Системная</option>
              <option value="light">Светлая</option>
              <option value="dark">Тёмная</option>
            </select>
          </label>
        </header>
        <div className="content">
          <section className="page-header">
            <div>
              <h1>Портфель экономии</h1>
              <p>
                Подберите мероприятия под бюджет и проверьте расчётный эффект на
                заданном горизонте.
              </p>
            </div>
            <span className="source-pill">Демонстрационные данные</span>
          </section>
          <section className="card lab-card">
            {options && <PortfolioImport datasetId={options.dataset_id} offices={options.offices} onComplete={() => {
              catalogVersion.current += 1;
              setRefreshingCatalog(true);
              setResult(undefined);
              setStatus("Обновляем каталог после импорта…");
              void request<Options>("/api/demo/savings-portfolio/options").then(data => {
                setOptions(data);
                setStatus("Каталог обновлён. Новые мероприятия добавлены в каталог; отметьте нужные для расчёта.");
              }).catch(() => setStatus("Импорт сохранён, но обновить каталог не удалось. Обновите страницу.")).finally(() => setRefreshingCatalog(false));
            }} />}
            <h2>Параметры портфеля</h2>
            <p className="lab-details">
              Оптимизация выбирает набор с максимальной экономией за горизонт за
              вычетом вложений. Ручной режим проверяет весь отмеченный набор.
              Меры по одному ОПС и ресурсу требуют совместной оценки эффекта.
            </p>
            {options && <><div className="lab-actions"><button type="button" className="button button-primary" onClick={() => {
              setCreateDirty(false); setCreateError(""); createDialog.current?.showModal();
            }}>Добавить мероприятие</button></div>
              <dialog ref={createDialog} className="portfolio-dialog" aria-labelledby="portfolio-create-title" onCancel={(event) => { event.preventDefault(); closeCreate(); }}>
              <h2 id="portfolio-create-title">Добавить мероприятие</h2>
              <p>Ручная оценка для выбранного отделения; экономия является прогнозом.</p>
              <form className="lab-form" onChange={() => setCreateDirty(true)} onSubmit={async (event) => {
                event.preventDefault();
                const form = event.currentTarget;
                const data = new FormData(event.currentTarget);
                const field = (name: string) => String(data.get(name) ?? "");
                const item = {title: field("title"), office_id: field("office_id"),
                  resource: field("resource"), capex_rub: field("capex_rub"), annual_net_savings_rub: field("annual_net_savings_rub")};
                setBusy(true);
                setCreateError("");
                try {
                  const saved = await request<Candidate>("/api/demo/savings-portfolio/measures", {
                    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(item),
                  });
                  setResult(undefined);
                  setOptions({...options, candidates: [...options.candidates, saved]});
                  setIncluded(current => current.length < MAX_SELECTED ? [...current, saved.id] : current);
                  setStatus(included.length < MAX_SELECTED ? "Мероприятие сохранено и выбрано для расчёта." : "Мероприятие сохранено. Чтобы добавить его в расчёт, сначала снимите выбор с другой позиции: предел — 200."); form.reset();
                  setCreateDirty(false); createDialog.current?.close();
                } catch (error) {
                  setCreateError(error instanceof Error ? error.message : "Не удалось сохранить мероприятие.");
                } finally { setBusy(false); }
              }}>
                <label className="field">Название<input name="title" required maxLength={160} /></label>
                <label className="field">ОПС<select name="office_id" required>{options.offices.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></label>
                <label className="field">Ресурс<select name="resource">{Object.entries(resources).map(([k,v]) => <option key={k} value={k}>{v}</option>)}</select></label>
                <label className="field">Вложения, ₽<input name="capex_rub" type="number" min="0" max="1000000000" step="0.01" required /></label>
                <label className="field">Чистая экономия, ₽/год<input name="annual_net_savings_rub" type="number" min="-1000000000" max="1000000000" step="0.01" required /><small>Отрицательное значение означает дополнительные расходы.</small></label>
                {createError && <p role="alert">{createError}</p>}
                <div className="portfolio-dialog-actions"><button className="button button-primary" disabled={busy}>Сохранить мероприятие</button>
                  <button type="button" className="button button-subtle" disabled={busy} onClick={closeCreate}>Отмена</button></div>
              </form></dialog></>}
            <form onSubmit={submit}>
              <fieldset
                disabled={busy}
                style={{ border: 0, margin: 0, padding: 0 }}
              >
                <div className="lab-form">
                  <label className="field">
                    Бюджет, ₽
                    <input
                      type="number"
                      min="0"
                      max="1000000000"
                      step="0.01"
                      required
                      value={budget}
                      onChange={(e) => {
                        changed();
                        setBudget(e.target.value);
                      }}
                    />
                  </label>
                  <label className="field">
                    Горизонт, мес.
                    <input
                      type="number"
                      min="1"
                      max="60"
                      step="1"
                      required
                      value={months}
                      onChange={(e) => {
                        changed();
                        setMonths(e.target.value);
                      }}
                    />
                  </label>
                  <label className="field">
                    Режим
                    <select
                      value={mode}
                      onChange={(e) => {
                        changed();
                        setMode(e.target.value);
                      }}
                    >
                      <option value="optimize">Оптимизация</option>
                      <option value="manual">Ручной набор</option>
                    </select>
                  </label>
                </div>
                <h3 className="lab-subheading" id="catalog-title">
                  Каталог мероприятий
                </h3>
                {(scenario.has("office_id") || scenario.has("region") || scenario.has("group") || scenario.has("resource")) && <p>При переходе для расчёта предварительно выбраны мероприятия в переданной области и по выбранному ресурсу. Можно изменить выбор вручную.</p>}
                <div className="lab-form">
                  <label className="field">Поиск мероприятия или отделения
                    <input type="search" value={catalogSearch} onChange={(event) => setCatalogSearch(event.target.value)} placeholder="Название, код или ОПС" />
                  </label>
                  <label className="field">Ресурс
                    <select value={catalogResource} onChange={(event) => setCatalogResource(event.target.value)}>
                      <option value="">Все ресурсы</option>
                      {Array.from(new Set(options?.candidates.map((item) => item.resource) ?? [])).sort().map((resource) =>
                        <option key={resource} value={resource}>{resources[resource] ?? resource}</option>)}
                    </select>
                  </label>
                  <label className="field">Сортировка
                    <select value={catalogSort} onChange={(event) => setCatalogSort(event.target.value)}>
                      <option value="name">По названию</option>
                      <option value="capex">Вложения: сначала меньше</option>
                      <option value="savings">Экономия: сначала больше</option>
                      <option value="payback">Окупаемость: сначала быстрее</option>
                    </select>
                  </label>
                  <button type="button" className="button button-subtle" onClick={() => { setCatalogSearch(""); setCatalogResource(""); }}>Сбросить фильтры</button>
                </div>
                {options && <p role="status">Показано {visibleCandidates.length} из {options.candidates.length}. Выбрано для расчёта: {included.length} из {MAX_SELECTED} возможных, включая скрытые фильтром.</p>}
                <div
                  className="table-wrap lab-table"
                  tabIndex={0}
                  aria-labelledby="catalog-title"
                >
                  <table>
                    <thead>
                      <tr>
                        <th scope="col">Мероприятие</th>
                        <th scope="col">ОПС</th>
                        <th scope="col">Ресурс</th>
                        <th scope="col">Вложения, ₽</th>
                        <th scope="col">Чистая экономия, ₽/год</th>
                        <th scope="col">Окупаемость, мес.</th>
                        <th scope="col">Учитывать</th>
                        <th scope="col">Обязательное</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleCandidates.length ? (
                        pageCandidates.map((item) => (
                          <tr key={item.id}>
                            <th scope="row">{item.title}</th>
                            <td>{item.office_id}</td>
                            <td>{resources[item.resource] ?? item.resource}</td>
                            <td>{display(item.capex_rub)}</td>
                            <td>{display(item.annual_net_savings_rub)}</td>
                            <td>{item.capex_rub != null && item.annual_net_savings_rub != null && Number(item.annual_net_savings_rub) > 0 ? displayPayback(Number(item.capex_rub) * 12 / Number(item.annual_net_savings_rub)) : "Нет оценки"}</td>
                            <td>
                              <input
                                type="checkbox"
                                aria-label={`Учитывать — ${item.title}, ${item.office_id}`}
                                checked={included.includes(item.id)}
                                disabled={!included.includes(item.id) && included.length >= MAX_SELECTED}
                                title={!included.includes(item.id) && included.length >= MAX_SELECTED ? "Снимите выбор с другой позиции: предел — 200" : undefined}
                                onChange={(e) =>
                                  include(item.id, e.target.checked)
                                }
                              />
                            </td>
                            <td>
                              <input
                                type="checkbox"
                                aria-label={`Обязательное мероприятие — ${item.title}, ${item.office_id}`}
                                disabled={!included.includes(item.id) || item.mandatory}
                                checked={included.includes(item.id) && (item.mandatory || required.includes(item.id))}
                                onChange={(e) => {
                                  changed();
                                  setRequired((current) =>
                                    e.target.checked
                                      ? [...current, item.id]
                                      : current.filter((id) => id !== item.id),
                                  );
                                }}
                              />
                            </td>
                          </tr>
                        ))
                      ) : (
                        <tr>
                          <td colSpan={8}>
                            {options
                              ? options.candidates.length ? "Нет мероприятий по выбранным фильтрам." : "Нет доступных мероприятий."
                              : "Загрузка…"}
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                {visibleCandidates.length > pageSize && <nav className="lab-actions" aria-label="Страницы каталога">
                  <button type="button" className="button button-subtle" disabled={page === 0} onClick={() => setCatalogPage(page - 1)}>Назад</button>
                  <span>Страница {page + 1} из {pageCount}</span>
                  <button type="button" className="button button-subtle" disabled={page + 1 >= pageCount} onClick={() => setCatalogPage(page + 1)}>Вперёд</button>
                </nav>}
                <div className="lab-actions">
                  <button
                    className="button button-primary"
                    type="submit"
                    disabled={!options?.candidates.length || refreshingCatalog}
                  >
                    Рассчитать портфель
                  </button>
                </div>
              </fieldset>
            </form>
            <p className="import-status lab-status" role="status">
              {status}
            </p>
          </section>
          {result && (
            <section className="card lab-card">
              <h2>Результат расчёта</h2>
              <p
                className="import-status lab-status"
                data-tone={result.status === "infeasible" ? "error" : "success"}
              >
                {result.status === "infeasible"
                  ? result.mode === "manual"
                    ? "Ручной набор нарушает ограничения."
                    : "Подобрать портфель с заданными ограничениями не удалось."
                  : result.mode === "manual"
                    ? "Ручной набор допустим."
                    : result.status === "feasible" ? "Найден допустимый портфель." : "Оптимальный портфель рассчитан."}
              </p>
              <details className="lab-details"><summary>Как рассчитано</summary><p>
                Модель {result.model_version} · {result.optimization ? "Результат оптимизации" : "Проверено наборов"}{" "}
                {result.optimization ? (result.optimization.optimal ? "Оптимум доказан" : `Допустимый план, верхняя оценка ${display(result.optimization.upper_bound_rub)} ₽`) : display(result.checked_combinations)}
              </p></details>
              <div
                className="table-wrap lab-table"
                tabIndex={0}
                aria-label="Экономика портфеля"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Показатель</th>
                      <th scope="col">Значение</th>
                    </tr>
                  </thead>
                  <tbody>
                    {metrics.map(([label, value]) => (
                      <tr key={label}>
                        <th scope="row">{label}</th>
                        <td>{label === "Простая окупаемость, мес." ? displayPayback(value) : display(value)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <CashFlow result={result} />
              <h3 className="lab-subheading" id="selected-title">
                Выбранные мероприятия
              </h3>
              <div
                className="table-wrap lab-table"
                tabIndex={0}
                aria-labelledby="selected-title"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Мероприятие</th>
                      <th scope="col">ОПС</th>
                      <th scope="col">Вложения, ₽</th>
                      <th scope="col">Чистая экономия, ₽/год</th>
                      <th scope="col">Статус</th>
                      <th scope="col">Действие</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.selected.length ? (
                      result.selected.map((item) => (
                        <tr key={item.id}>
                          <th scope="row">{item.title}</th>
                          <td>{item.office_id}</td>
                          <td>{display(item.capex_rub)}</td>
                          <td>{display(item.annual_net_savings_rub)}</td>
                          <td>{item.required ? "Обязательное" : "Выбрано"}</td>
                          <td><a href={`/operations?${new URLSearchParams({ office_id: item.office_id,
                            portfolio_title: item.title,
                            portfolio_context: `Мера портфеля ${item.id}; ресурс: ${resources[item.resource] ?? item.resource}; вложения: ${display(item.capex_rub)} ₽; ожидаемая чистая экономия: ${display(item.annual_net_savings_rub)} ₽/год (оценка).`,
                          })}`}>Подготовить работу</a></td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={6}>Нет выбранных мероприятий.</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <h3 className="lab-subheading" id="excluded-title">
                Исключённые мероприятия
              </h3>
              <div
                className="table-wrap lab-table"
                tabIndex={0}
                aria-labelledby="excluded-title"
              >
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Мероприятие</th>
                      <th scope="col">ОПС</th>
                      <th scope="col">Причина</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.excluded.length ? (
                      result.excluded.map((item) => (
                        <tr key={item.id}>
                          <th scope="row">{item.title}</th>
                          <td>{item.office_id}</td>
                          <td>{item.reason}</td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={3}>Нет исключённых мероприятий.</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              {result.warnings.length > 0 && (
                <ul className="lab-details">
                  {result.warnings.map((warning) => (
                    <li key={warning}>{warning}</li>
                  ))}
                </ul>
              )}
              <div className="lab-actions">
                <button
                  className="button button-subtle"
                  type="button"
                  onClick={download}
                >
                  Скачать расчёт (JSON)
                </button>
              </div>
            </section>
          )}
          <section className="card lab-card">
            <h2 id="evidence-title">Оценка экономии за прошлые периоды</h2>
            <p className="lab-details">
              Прогноз показывает ожидаемую экономию за указанный период. Парная
              оценка использует синтетические наблюдения и расчётную базу только
              за дни, для которых доступны обе величины. Исторические оценки
              показаны отдельно от плановой годовой экономии портфеля.
            </p>
            <div
              className="table-wrap lab-table"
              tabIndex={0}
              aria-labelledby="evidence-title"
            >
              <table>
                <thead>
                  <tr>
                    <th scope="col">Мероприятие</th>
                    <th scope="col">ОПС</th>
                    <th scope="col">Период</th>
                    <th scope="col">Прогноз экономии, кВт·ч</th>
                    <th scope="col">Парная экономия, кВт·ч</th>
                    <th scope="col">Парная экономия, ₽</th>
                    <th scope="col">Покрытие, дни</th>
                    <th scope="col">Вложения, ₽</th>
                    <th scope="col">Источник</th>
                  </tr>
                </thead>
                <tbody>
                  {options?.evidence.length ? (
                    options.evidence.map((item) => (
                      <tr key={item.id}>
                        <th scope="row">{item.title}</th>
                        <td>{item.office_id}</td>
                        <td>
                          С {displayCalendarDate(item.period_start)} до {displayCalendarDate(item.period_end)} (не
                          включительно)
                        </td>
                        <td>{display(item.expected_kwh)}</td>
                        <td>{display(item.paired_kwh)}</td>
                        <td>{display(item.paired_rub)}</td>
                        <td>
                          {display(item.covered_days)} из{" "}
                          {display(item.total_days)}
                        </td>
                        <td>{display(item.capex_rub)}</td>
                        <td>
                          {item.origin === "paired_synthetic_model"
                            ? "Синтетический архив"
                            : item.origin}
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan={9}>
                        {options
                          ? "Нет оценок за прошлые периоды."
                          : loadFailed
                            ? "Не удалось загрузить оценки за прошлые периоды."
                            : "Загрузка оценок…"}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </main>
    </>
  );
}
flushSync(() => createRoot(document.getElementById("root")!).render(<App />));
