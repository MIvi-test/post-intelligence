import { useCallback, useEffect, useRef, useState } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";

type Run = {
  id: string;
  office_id: string;
  as_of: string;
  created_at: string;
  rerun_of: string | null;
  forecast_only: boolean;
};
type Metric = {
  baseline: { value: number | null };
  variant: { value: number | null };
  delta: number | null;
  unit: string;
};
type Risk = { id: string; probability: number };
type Detail = {
  run: Run;
  result: {
    snapshot_id: string;
    snapshot_version: string | number;
    versions: Record<string, string>;
    comparison: Record<string, Metric>;
    overrides: { data?: { replacements?: { id: string; date: string }[] } };
    baseline: { analytical: { risks: Risk[] } };
    variant: { analytical: { risks: Risk[] } };
    asset_catalog: { id: string; age_years: number }[];
    [key: string]: unknown;
  };
};
type Page = { runs: Run[]; next_offset: number | null };

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options);
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    throw new Error("Сервер вернул некорректный ответ.");
  }
  if (!response.ok) {
    const message =
      typeof payload === "object" &&
      payload !== null &&
      "error" in payload &&
      typeof payload.error === "string"
        ? payload.error
        : "Не удалось выполнить запрос.";
    throw new Error(message);
  }
  return payload as T;
}

function date(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleString("ru-RU");
}

function metric(
  value: number | null | undefined,
  unit = "",
  delta = false,
): string {
  if (value == null) return "н/д";
  const percentage = unit === "probability" || unit === "ratio";
  const formatted = new Intl.NumberFormat("ru-RU", {
    maximumFractionDigits: 4,
    signDisplay: delta ? "exceptZero" : "auto",
  }).format(percentage ? value * 100 : value);
  return percentage ? `${formatted} ${delta ? "п. п." : "%"}` : formatted;
}

function History() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [offset, setOffset] = useState<number | null>(0);
  const [filter, setFilter] = useState("");
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem("pei-theme") || "system";
    } catch {
      return "system";
    }
  });
  const [listStatus, setListStatus] = useState("Загрузка истории…");
  const [listBusy, setListBusy] = useState(false);
  const [listFailed, setListFailed] = useState(false);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [status, setStatus] = useState("");
  const [repeatBusy, setRepeatBusy] = useState(false);
  const listRequest = useRef(0);
  const detailRequest = useRef(0);

  useEffect(() => {
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const resolved =
        theme === "system" ? (system.matches ? "dark" : "light") : theme;
      document.documentElement.dataset.theme = resolved;
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute("content", resolved === "dark" ? "#191229" : "#23183b");
    };
    apply();
    system.addEventListener("change", apply);
    return () => system.removeEventListener("change", apply);
  }, [theme]);

  const load = useCallback(async (start: number, reset = false) => {
    const current = ++listRequest.current;
    setListBusy(true);
    setListFailed(false);
    setListStatus("Загрузка истории…");
    try {
      const page = await request<Page>(
        `/api/demo/simulation/history?offset=${start}`,
      );
      if (current !== listRequest.current) return;
      setRuns((previous) => (reset ? page.runs : [...previous, ...page.runs]));
      setOffset(page.next_offset);
      setListStatus(
        page.runs.length || !reset
          ? "Выберите запуск, чтобы открыть результат."
          : "Сохранённых запусков пока нет.",
      );
    } catch (error) {
      if (current !== listRequest.current) return;
      setListStatus(
        `Не удалось загрузить историю: ${error instanceof Error ? error.message : "ошибка"}`,
      );
      setListFailed(true);
      if (reset) setOffset(0);
    } finally {
      if (current === listRequest.current) setListBusy(false);
    }
  }, []);

  const open = useCallback(async (id: string, push = false) => {
    const current = ++detailRequest.current;
    setDetail(null);
    setRepeatBusy(false);
    setStatus("Загрузка результата…");
    if (push)
      history.pushState(
        null,
        "",
        `/simulation/history?id=${encodeURIComponent(id)}`,
      );
    try {
      const payload = await request<Detail>(
        `/api/demo/simulation/history/${encodeURIComponent(id)}`,
      );
      if (current !== detailRequest.current) return;
      setDetail(payload);
      setStatus("Результат загружен.");
    } catch (error) {
      if (current === detailRequest.current)
        setStatus(
          `Не удалось открыть запуск: ${error instanceof Error ? error.message : "ошибка"}`,
        );
    }
  }, []);

  useEffect(() => {
    void load(0, true);
    const restore = () => {
      const id = new URLSearchParams(location.search).get("id");
      if (id) void open(id);
      else {
        ++detailRequest.current;
        setDetail(null);
        setStatus("");
      }
    };
    restore();
    window.addEventListener("popstate", restore);
    return () => {
      ++listRequest.current;
      ++detailRequest.current;
      window.removeEventListener("popstate", restore);
    };
  }, [load, open]);

  async function repeat() {
    if (!detail || repeatBusy) return;
    const current = ++detailRequest.current;
    setRepeatBusy(true);
    setStatus("Повторный расчёт…");
    try {
      const payload = await request<Detail>(
        "/api/demo/simulation/history/repeat",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: detail.run.id }),
        },
      );
      if (current !== detailRequest.current) return;
      setDetail(payload);
      history.replaceState(
        null,
        "",
        `/simulation/history?id=${encodeURIComponent(payload.run.id)}`,
      );
      setStatus(`Повтор создан: ${payload.run.id}.`);
      void load(0, true);
    } catch (error) {
      if (current === detailRequest.current)
        setStatus(
          `Не удалось повторить расчёт: ${error instanceof Error ? error.message : "ошибка"}`,
        );
    } finally {
      if (current === detailRequest.current) setRepeatBusy(false);
    }
  }

  function exportJson() {
    if (!detail) return;
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(detail, null, 2)], { type: "application/json" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = `pei-simulation-${detail.run.id}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const link = (id: string, text: string) => (
    <a
      href={`/simulation/history?id=${encodeURIComponent(id)}`}
      onClick={(event) => {
        if (
          event.button ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        )
          return;
        event.preventDefault();
        void open(id, true);
      }}
    >
      {text}
    </a>
  );
  const visible = runs.filter((run) =>
    `${run.office_id} ${run.id} ${run.as_of} ${displayCalendarDate(run.as_of)}`
      .toLocaleLowerCase()
      .includes(filter.toLocaleLowerCase().trim()),
  );
  const before = new Map(
    detail?.result.baseline.analytical.risks.map((risk) => [
      risk.id,
      risk.probability,
    ]),
  );
  const after = new Map(
    detail?.result.variant.analytical.risks.map((risk) => [
      risk.id,
      risk.probability,
    ]),
  );
  const replacement = detail?.result.overrides.data?.replacements?.[0];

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
            <strong>История расчётов</strong>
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
              <h1>История расчётов ОПС</h1>
              <p>
                Сохранённые прогнозы и сравнения замены в локальной
                демонстрации.
              </p>
            </div>
            <span className="source-pill">
              <span aria-hidden="true"></span>Демонстрационные данные
            </span>
          </section>
          <section className="card lab-card" aria-labelledby="history-title">
            <h2 id="history-title">Запуски</h2>
            <label className="field">
              Фильтр загруженных запусков по ОПС, ID или дате
              <input
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
              />
            </label>
            <p className="lab-details" role="status">
              {listStatus}
            </p>
            <div
              className="table-wrap lab-table"
              tabIndex={0}
              aria-label="Сохранённые запуски"
            >
              <table>
                <thead>
                  <tr>
                    <th>Запуск</th>
                    <th>ОПС</th>
                    <th>Дата среза</th>
                    <th>Назначение</th>
                    <th>Создан</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((run) => (
                    <tr key={run.id}>
                      <td>
                        {link(
                          run.id,
                          run.rerun_of === null ? "Открыть" : "Открыть повтор",
                        )}
                      </td>
                      <td>{run.office_id}</td>
                      <td>{displayCalendarDate(run.as_of)}</td>
                      <td>{run.forecast_only ? "Прогноз" : "Замена"}</td>
                      <td>{date(run.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(offset !== null || listFailed) && (
              <div className="lab-actions">
                <button
                  className="button button-subtle"
                  disabled={listBusy}
                  onClick={() => void load(offset ?? 0)}
                >
                  {listFailed ? "Повторить загрузку" : "Показать ещё"}
                </button>
              </div>
            )}
          </section>
          {detail && (
            <section
              className="card lab-card"
              aria-labelledby="history-detail-title"
            >
              <h2 id="history-detail-title">Результат запуска</h2>
              <p className="lab-details">
                Запуск {detail.run.id} · ОПС {detail.run.office_id} · Срез{" "}
                {displayCalendarDate(detail.run.as_of)} ·{" "}
                {detail.run.forecast_only ? "Прогноз" : "Замена"} · Создан{" "}
                {date(detail.run.created_at)}
              </p>
              <p className="lab-details">
                Снимок {detail.result.snapshot_id} /{" "}
                {detail.result.snapshot_version} · Версии моделей:{" "}
                {Object.entries(detail.result.versions || {})
                  .map(([name, value]) => `${name}: ${value}`)
                  .join(", ") || "н/д"}
              </p>
              {detail.run.rerun_of && (
                <p className="lab-details">
                  Повтор запуска{" "}
                  {link(detail.run.rerun_of, detail.run.rerun_of)}
                </p>
              )}
              {replacement && (
                <p className="lab-details">
                  Замена {replacement.id} с {displayCalendarDate(replacement.date)}.
                </p>
              )}
              <div
                className="table-wrap lab-table"
                tabIndex={0}
                aria-label="Сравнение результатов"
              >
                <table>
                  <thead>
                    <tr>
                      <th>Показатель</th>
                      <th>Без замены</th>
                      <th>Вариант</th>
                      <th>Изменение</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      ["expected_failures", "Ожидаемые первые отказы"],
                      ["capex", "Капитальные затраты, ₽"],
                    ].map(([key, label]) => {
                      const item = detail.result.comparison[key];
                      return (
                        <tr key={key}>
                          <th scope="row">{label}</th>
                          <td>{metric(item?.baseline.value, item?.unit)}</td>
                          <td>{metric(item?.variant.value, item?.unit)}</td>
                          <td>{metric(item?.delta, item?.unit, true)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <h3 className="lab-subheading">
                Оборудование сохранённого снимка
              </h3>
              <div
                className="table-wrap lab-table"
                tabIndex={0}
                aria-label="Прогноз по оборудованию"
              >
                <table>
                  <thead>
                    <tr>
                      <th>Позиция</th>
                      <th>Возраст, лет</th>
                      <th>Риск без замены</th>
                      <th>Риск в сценарии</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.result.asset_catalog.map((asset) => (
                      <tr key={asset.id}>
                        <th scope="row">{asset.id}</th>
                        <td>{metric(asset.age_years)}</td>
                        <td>{metric(before.get(asset.id), "probability")}</td>
                        <td>
                          {detail.run.forecast_only
                            ? "—"
                            : metric(after.get(asset.id), "probability")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <details>
                <summary>
                  Просмотреть сохранённый результат и снимок (JSON)
                </summary>
                <pre style={{ overflow: "auto", maxHeight: "30rem" }}>
                  {JSON.stringify(detail.result, null, 2)}
                </pre>
              </details>
              <div className="lab-actions">
                <button
                  className="button button-primary"
                  disabled={repeatBusy}
                  onClick={() => void repeat()}
                >
                  Повторить расчёт
                </button>
                <button className="button button-subtle" onClick={exportJson}>
                  Скачать полный JSON
                </button>
                <a
                  className="button button-subtle"
                  href={`/infrastructure-map?${new URLSearchParams({ run_id: detail.run.id })}`}
                >
                  На карте
                </a>
              </div>
            </section>
          )}
          <p
            className="import-status lab-status"
            role="status"
            aria-live="polite"
          >
            {status}
          </p>
        </div>
      </main>
    </>
  );
}

const root = document.getElementById("root");
if (root) flushSync(() => createRoot(root).render(<History />));
