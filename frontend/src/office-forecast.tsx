import { useEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import * as echarts from "./charts";
import "./office-forecast.css";

type Office = { id: string; name: string; region_id: string; timezone: string };
type Asset = { id: string; type: string; quantity: number; age_years: number };
type Options = { offices: Office[]; date_min: string; date_max: string };
type Catalog = { as_of: string; end_exclusive: string; assets: Asset[] };
type Risk = { id: string; probability: number };
type Metric = {
  baseline: { value: number | null };
  variant: { value: number | null };
  delta: number | null;
  unit: string;
};
type Result = {
  office_id: string;
  forecast_only: boolean;
  asset_catalog: Asset[];
  baseline: { analytical: { risks: Risk[]; expected_failures: number } };
  variant: { analytical: { risks: Risk[]; expected_failures: number } };
  comparison: Record<string, Metric>;
  period: { start: string; end: string };
  versions: Record<string, string>;
  history_run?: { id: string };
};

const names: Record<string, string> = {
  lighting: "Освещение",
  pc: "Компьютер",
  pos: "Касса",
  scanner: "Сканер",
  convector: "Конвектор",
  hvac: "Кондиционер",
  printer: "Принтер",
  scales: "Весы",
  network: "Сетевое оборудование",
  ups: "ИБП",
  security: "Охранное оборудование",
  kettle: "Чайник",
  gas_boiler: "Газовый котёл",
  heat_exchanger: "Теплообменник",
  fan: "Вентилятор",
  water_heater: "Водонагреватель",
  pump: "Насос",
};
const format = (value: number | null | undefined, digits = 4) =>
  value == null
    ? "н/д"
    : new Intl.NumberFormat("ru-RU", { maximumFractionDigits: digits }).format(
        value,
      );
const percent = (value: number | undefined) =>
  value == null ? "н/д" : `${format(value * 100)} %`;
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
  return data as T;
}
function lastDay(exclusive: string) {
  const day = new Date(`${exclusive}T00:00:00Z`);
  day.setUTCDate(day.getUTCDate() - 1);
  return day.toISOString().slice(0, 10);
}
function ForecastChart({ result }: { result: Result }) {
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!container.current) return;
    const chart = echarts.init(container.current);
    const values = [
      result.baseline.analytical.expected_failures,
      ...(result.forecast_only
        ? []
        : [result.variant.analytical.expected_failures]),
    ];
    chart.setOption({
      color: ["#6852b3"],
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        valueFormatter: (value: number) => `${format(value)} ожидаемых отказов`,
      },
      grid: { left: 64, right: 24, top: 28, bottom: 58 },
      xAxis: {
        type: "category",
        data: result.forecast_only
          ? ["Без замены"]
          : ["Без замены", "С заменой"],
        axisLabel: { fontSize: 13 },
      },
      yAxis: { type: "value", name: "Отказы", min: 0 },
      series: [
        {
          type: "bar",
          data: values,
          barMaxWidth: 90,
          label: {
            show: true,
            position: "top",
            formatter: ({ value }: { value: number }) => format(value),
          },
        },
      ],
    });
    const resize = () => chart.resize();
    window.addEventListener("resize", resize);
    return () => {
      window.removeEventListener("resize", resize);
      chart.dispose();
    };
  }, [result]);
  return (
    <div
      ref={container}
      className="forecast-chart"
      role="img"
      aria-label="Ожидаемое число первых отказов за год: сравнение без замены и с заменой. Значения приведены в таблице ниже."
    />
  );
}
function App() {
  const [options, setOptions] = useState<Options>();
  const [office, setOffice] = useState("");
  const [asOf, setAsOf] = useState("");
  const [catalog, setCatalog] = useState<Catalog>();
  const [asset, setAsset] = useState("");
  const [replacement, setReplacement] = useState("");
  const [save, setSave] = useState(false);
  const [result, setResult] = useState<Result>();
  const [catalogStatus, setCatalogStatus] = useState("Загрузка отделений…");
  const [status, setStatus] = useState("Ещё не запускалось");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    request<Options>("/api/demo/simulation/office/options", {
      signal: controller.signal,
    })
      .then((data) => {
        setOptions(data);
        const query = new URLSearchParams(location.search);
        const requestedOffice = query.get("office_id");
        const requestedDate = query.get("as_of");
        setOffice(
          data.offices.some((item) => item.id === requestedOffice)
            ? requestedOffice!
            : (data.offices[0]?.id ?? ""),
        );
        setAsOf(
          requestedDate &&
            requestedDate >= data.date_min &&
            requestedDate <= data.date_max
            ? requestedDate
            : data.date_max,
        );
        if (!data.offices.length)
          setCatalogStatus("Нет доступных отделений для расчёта.");
      })
      .catch((error) => {
        if (!controller.signal.aborted) setCatalogStatus(error.message);
      });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (
      !options ||
      !office ||
      !asOf ||
      asOf < options.date_min ||
      asOf > options.date_max
    )
      return;
    const controller = new AbortController();
    setCatalog(undefined);
    setAsset("");
    setReplacement("");
    setResult(undefined);
    setCatalogStatus("Загрузка активов…");
    request<Catalog>(
      `/api/demo/simulation/office/assets?${new URLSearchParams({ office_id: office, as_of: asOf })}`,
      { signal: controller.signal },
    )
      .then((data) => {
        setCatalog(data);
        setCatalogStatus(
          data.assets.length
            ? `Активных позиций: ${data.assets.length}. Дата замены — до ${lastDay(data.end_exclusive)} включительно.`
            : "На дату среза в архиве нет активных позиций для этого ОПС.",
        );
      })
      .catch((error) => {
        if (!controller.signal.aborted) setCatalogStatus(error.message);
      });
    return () => controller.abort();
  }, [office, asOf, options]);
  function changed() {
    setResult(undefined);
    setStatus("Параметры изменились. Запустите новый расчёт.");
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setResult(undefined);
    setStatus("Идёт расчёт…");
    const payload = {
      office_id: office,
      as_of: asOf,
      ...(save ? { save: true } : {}),
      ...(asset ? { asset_id: asset, replacement_date: replacement } : {}),
    };
    try {
      const data = await request<Result>("/api/demo/simulation/office", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setResult(data);
      setStatus("Расчёт завершён.");
    } catch (error) {
      setStatus(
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
    link.download = "pei-office-simulation.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const before = new Map(
    result?.baseline.analytical.risks.map((item) => [
      item.id,
      item.probability,
    ]),
  );
  const after = new Map(
    result?.variant.analytical.risks.map((item) => [item.id, item.probability]),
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
            <strong>Энергообзор</strong>
            <span>Почтовая сеть</span>
          </div>
        </div>
        <nav className="rail-nav" aria-label="Разделы">
          <a href="/">Обзор</a>
          <a href="/registry">Реестр ОПС</a>
          <a href="/operations">Календарь работ</a>
          <a href="/simulation" className="rail-current">
            Симуляция
          </a>
        </nav>
      </aside>
      <main id="main">
        <header className="topbar">
          <div className="topbar-location">
            <a href="/simulation">Симуляция</a>
            <span aria-hidden="true">/</span>
            <strong>Прогноз по ОПС</strong>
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
              <h1>Прогноз по ОПС</h1>
              <p>
                Первые отказы на 365 календарных дней и сравнение с заменой
                одной позиции.
              </p>
            </div>
            <span className="source-pill">Демонстрационные данные</span>
          </section>
          <nav className="lab-nav" aria-label="Сохранённые расчёты">
            <a className="button button-subtle" href="/simulation/history">
              История расчётов
            </a>
          </nav>
          <section className="card lab-card">
            <h2>Параметры прогноза</h2>
            <p className="lab-details">
              Данные синтетические. В прогноз входят позиции, действующие на
              дату среза. Модель Вейбулла: β = 2, η — срок службы из архива.
              Один идентификатор считается одной позицией независимо от
              количества. Оценивается только первый отказ.
            </p>
            <form className="lab-form" onSubmit={submit}>
              <fieldset className="forecast-fields" disabled={busy}>
                <label className="field">
                  Отделение
                  <select
                    required
                    value={office}
                    disabled={!options?.offices.length}
                    onChange={(e) => {
                      changed();
                      setOffice(e.target.value);
                    }}
                  >
                    {!office && (
                      <option value="">Нет доступных отделений</option>
                    )}
                    {options?.offices.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.name} · {item.region_id} · {item.timezone}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  Дата среза
                  <input
                    type="date"
                    required
                    value={asOf}
                    min={options?.date_min}
                    max={options?.date_max}
                    disabled={!options}
                    onChange={(e) => {
                      changed();
                      setAsOf(e.target.value);
                    }}
                  />
                </label>
                <label className="field">
                  Замена позиции
                  <select
                    value={asset}
                    disabled={!catalog?.assets.length}
                    onChange={(e) => {
                      changed();
                      setAsset(e.target.value);
                      setReplacement(e.target.value ? asOf : "");
                    }}
                  >
                    <option value="">Без замены — только прогноз</option>
                    {catalog?.assets.map((item) => (
                      <option key={item.id} value={item.id}>
                        {names[item.type] ?? item.type} · {item.id}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  Дата замены
                  <input
                    type="date"
                    value={replacement}
                    min={asOf}
                    max={catalog ? lastDay(catalog.end_exclusive) : undefined}
                    disabled={!asset}
                    required={!!asset}
                    onChange={(e) => {
                      changed();
                      setReplacement(e.target.value);
                    }}
                  />
                </label>
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={save}
                    onChange={(e) => setSave(e.target.checked)}
                  />{" "}
                  Сохранить в историю
                </label>
                <button
                  className="button button-primary"
                  type="submit"
                  disabled={
                    !catalog?.assets.length ||
                    !asOf ||
                    asOf < (options?.date_min ?? "") ||
                    asOf > (options?.date_max ?? "")
                  }
                >
                  Рассчитать
                </button>
              </fieldset>
            </form>
            <p className="lab-details" role="status">
              {catalogStatus}
            </p>
            <p className="import-status lab-status" role="status">
              {status}
            </p>
          </section>
          {result && (
            <section className="card lab-card">
              <h2>Прогноз</h2>
              <p className="lab-details">
                {result.office_id} · Срез {result.period.start} · Конец периода{" "}
                {result.period.end} (не включительно) · Модели{" "}
                {Object.values(result.versions).join(", ")}
              </p>
              <p className="lab-details">
                Позиций в прогнозе: {result.asset_catalog.length}. Ожидаемые
                первые отказы без замены:{" "}
                {format(result.baseline.analytical.expected_failures)}.
              </p>
              {result.history_run && (
                <p>
                  <a
                    href={`/simulation/history?id=${encodeURIComponent(result.history_run.id)}`}
                  >
                    Открыть сохранённый запуск
                  </a>
                </p>
              )}
              <h3>Ожидаемые первые отказы за год</h3>
              <ForecastChart result={result} />
              <div className="table-wrap lab-table" tabIndex={0}>
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Показатель</th>
                      <th scope="col">Без замены</th>
                      {!result.forecast_only && (
                        <>
                          <th scope="col">С заменой</th>
                          <th scope="col">Изменение</th>
                        </>
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      ["expected_failures", "Ожидаемые первые отказы"],
                      ...(!result.forecast_only
                        ? [["capex", "Стоимость замены, ₽"]]
                        : []),
                    ].map(([key, label]) => {
                      const metric = result.comparison[key];
                      return (
                        metric && (
                          <tr key={key}>
                            <th scope="row">{label}</th>
                            <td>
                              {format(
                                metric.baseline.value,
                                key === "capex" ? 2 : 4,
                              )}
                            </td>
                            {!result.forecast_only && (
                              <>
                                <td>
                                  {format(
                                    metric.variant.value,
                                    key === "capex" ? 2 : 4,
                                  )}
                                </td>
                                <td>
                                  {format(
                                    metric.delta,
                                    key === "capex" ? 2 : 4,
                                  )}
                                </td>
                              </>
                            )}
                          </tr>
                        )
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <h3>Риск по позициям</h3>
              <div className="table-wrap lab-table" tabIndex={0}>
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Позиция</th>
                      <th scope="col">Количество</th>
                      <th scope="col">Возраст, лет</th>
                      <th scope="col">Риск без замены</th>
                      {!result.forecast_only && (
                        <th scope="col">Риск с заменой</th>
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {result.asset_catalog.map((item) => (
                      <tr key={item.id}>
                        <th scope="row">
                          {names[item.type] ?? item.type} · {item.id}
                        </th>
                        <td>{item.quantity}</td>
                        <td>{format(item.age_years, 2)}</td>
                        <td>{percent(before.get(item.id))}</td>
                        {!result.forecast_only && (
                          <td>{percent(after.get(item.id))}</td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="lab-details">
                Стоимость замены взята из архива без пересчёта цены. Эффект на
                энергопотребление и окупаемость без отдельной модели не
                рассчитаны.
              </p>
              <div className="lab-actions">
                <button
                  className="button button-subtle"
                  type="button"
                  onClick={download}
                >
                  Скачать входы и результаты (JSON)
                </button>
              </div>
            </section>
          )}
        </div>
      </main>
    </>
  );
}

flushSync(() => createRoot(document.getElementById("root")!).render(<App />));
