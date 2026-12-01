import { type FormEvent, useEffect, useState } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";
import "./geography-import.css";

const maxCsvBytes = 512 * 1024;
const actionLabels = {
  create: "Добавление",
  update: "Обновление",
  unchanged: "Без изменений",
  blocked: "Ошибка",
};
type Action = keyof typeof actionLabels;
type Source = { label: string; url: string; as_of: string };
type ImportInput = { csv: string; source: Source } | { pilot: "veliky-novgorod" | "veliky-novgorod-additional" };
type ImportResult = {
  rows: {
    line: number;
    code: string;
    name: string;
    region_id: string;
    lat: number | null;
    lon: number | null;
    action: Action;
    issue: string | null;
  }[];
  counts: Record<Action, number>;
  token: string | null;
  source: Source;
};

async function request(
  step: "preview" | "confirm",
  payload: ImportInput & { token?: string },
): Promise<ImportResult> {
  const response = await fetch(`/api/map/geo-import/${step}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const fallback =
      response.status === 403
        ? "Для импорта требуется право настройки реестра."
        : "Не удалось выполнить запрос. Повторите проверку файла.";
    throw new Error(typeof data?.error === "string" ? data.error : fallback);
  }
  return response.json();
}

function ImportPreview({
  result,
  applied,
}: {
  result: ImportResult;
  applied: boolean;
}) {
  const countLabels: Record<Action, string> = {
    create: applied ? "Добавлено" : "Будет добавлено",
    update: applied ? "Обновлено" : "Будет обновлено",
    unchanged: "Без изменений",
    blocked: "Ошибок",
  };

  return (
    <>
      <h2 id="geo-result-heading">
        {applied ? "Результат импорта" : "Предпросмотр импорта"}
      </h2>
      <p>
        <a href={result.source.url} target="_blank" rel="noreferrer">{result.source.label}</a>
        {` · ${displayCalendarDate(result.source.as_of)}`}
      </p>
      <dl className="geo-import-counts">
        {(Object.keys(countLabels) as Action[]).map((action) => (
          <div key={action}>
            <dt>{countLabels[action]}</dt>
            <dd>{result.counts[action]}</dd>
          </div>
        ))}
      </dl>
      {result.counts.blocked > 0 && (
        <p className="registry-message" data-tone="error">
          Исправьте строки с ошибками, загрузите исправленный CSV и снова
          проверьте файл.
        </p>
      )}
      <div
        className="geo-import-table"
        role="region"
        aria-label="Строки файла CSV"
        tabIndex={0}
      >
        <table>
          <thead>
            <tr>
              <th scope="col">Строка CSV</th>
              <th scope="col">Код ОПС</th>
              <th scope="col">Название</th>
              <th scope="col">Код региона</th>
              <th scope="col">Широта, долгота</th>
              <th scope="col">Действие</th>
              <th scope="col">Причина ошибки</th>
            </tr>
          </thead>
          <tbody>
            {result.rows.map((row) => (
              <tr key={row.line}>
                <td>{row.line}</td>
                <td>{row.code || "—"}</td>
                <td>{row.name || "—"}</td>
                <td>{row.region_id || "—"}</td>
                <td>
                  {Number.isFinite(row.lat) && Number.isFinite(row.lon)
                    ? `${row.lat}, ${row.lon}`
                    : "—"}
                </td>
                <td data-error={row.action === "blocked" || undefined}>
                  {actionLabels[row.action]}
                </td>
                <td>{row.issue || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function GeographyImport() {
  const [access, setAccess] = useState<"loading" | "allowed" | "denied">(
    "loading",
  );
  const [file, setFile] = useState<File>();
  const [source, setSource] = useState<Source>({
    label: "",
    url: "",
    as_of: "",
  });
  const [preview, setPreview] = useState<{
    input: ImportInput;
    result: ImportResult;
  }>();
  const [applied, setApplied] = useState<ImportResult>();
  const [busy, setBusy] = useState<"preview" | "confirm">();
  const [error, setError] = useState("");

  useEffect(() => {
    window.peiSession
      .then(() =>
        setAccess(window.peiCan("registry.configure") ? "allowed" : "denied"),
      )
      .catch(() => {
        setError("Не удалось проверить права доступа. Обновите страницу.");
        setAccess("denied");
      });
  }, []);

  function clearResult() {
    setPreview(undefined);
    setApplied(undefined);
    setError("");
  }

  function updateSource(field: keyof Source, value: string) {
    clearResult();
    setSource({ ...source, [field]: value });
  }

  async function previewImport(load: () => ImportInput | Promise<ImportInput>) {
    if (access !== "allowed" || busy) return;
    clearResult();
    setBusy("preview");
    try {
      const input = await load();
      const result = await request("preview", input);
      setPreview({ input, result });
    } catch (error) {
      setError(error instanceof Error ? error.message : "Не удалось проверить координаты.");
    } finally {
      setBusy(undefined);
    }
  }

  function checkFile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file) return;
    void previewImport(async () => {
      if (file.size === 0 || file.size > maxCsvBytes)
        throw new Error(file.size ? "Размер файла превышает 512 КиБ." : "Файл CSV пуст.");
      const bytes = await file.arrayBuffer();
      let csv: string;
      try {
        csv = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
      } catch {
        throw new Error("Сохраните файл CSV в кодировке UTF-8.");
      }
      return {
        csv,
        source: {
          ...source,
          label: source.label.trim(),
          url: source.url.trim(),
        },
      };
    });
  }

  async function confirm() {
    if (
      access !== "allowed" ||
      busy ||
      !preview?.result.token ||
      preview.result.counts.blocked
    )
      return;
    setBusy("confirm");
    setError("");
    try {
      const result = await request("confirm", {
        ...preview.input,
        token: preview.result.token,
      });
      setApplied(result);
    } catch (error) {
      setError(
        error instanceof Error
          ? error.message
          : "Не удалось подтвердить импорт.",
      );
    } finally {
      setPreview(undefined);
      setBusy(undefined);
    }
  }

  const result = applied ?? preview?.result;
  const importedRegions = new Set(applied?.rows.map((row) => row.region_id));
  const mapQuery = new URLSearchParams({ mode: "road" });
  if (importedRegions.size === 1) mapQuery.set("region", [...importedRegions][0]);
  return (
    <>
      <section className="page-header">
        <h1>Импорт географии ОПС</h1>
        <a className="button button-subtle" href="/infrastructure-map?mode=road">
          К карте ОПС
        </a>
      </section>
      {access === "loading" && (
        <p className="registry-message" role="status">
          Проверка прав доступа…
        </p>
      )}
      {access === "denied" && !error && (
        <p className="registry-message">
          Для импорта требуется право настройки реестра.
        </p>
      )}
      {access === "allowed" && (
        <div className="geo-import">
          <section className="card geo-import-card" aria-labelledby="geo-pilot-heading">
            <h2 id="geo-pilot-heading">Великий Новгород</h2>
            <p>19 отделений из двух сверенных выборок. Источник координат указан в предпросмотре.</p>
            <div className="geo-import-actions">
              <button className="button" type="button" disabled={Boolean(busy)}
                onClick={() => void previewImport(() => ({ pilot: "veliky-novgorod" }))}>
                Проверить пилотные ОПС
              </button>
              <a href="/geography/pilot.csv" download>Скачать пилотный CSV</a>
            </div>
            <div className="geo-import-actions">
              <button className="button" type="button" disabled={Boolean(busy)}
                onClick={() => void previewImport(() => ({ pilot: "veliky-novgorod-additional" }))}>
                Проверить ещё 14 ОПС
              </button>
              <a href="/geography/novgorod-additional.csv" download>Скачать дополнительный CSV</a>
            </div>
          </section>
          <form
            className="card geo-import-card"
            onSubmit={checkFile}
            aria-labelledby="geo-source-heading"
          >
            <h2 id="geo-source-heading">Файл и источник данных</h2>
            <p>
              Подготовьте CSV в кодировке UTF-8 до 512 КиБ. Укажите координаты в
              десятичных градусах с точкой и часовой пояс в формате IANA.
              Существующие ОПС определяются по коду.
            </p>
            <p className="geo-import-columns">
              Первая строка файла должна содержать{" "}
              <code>
                code,name,region_id,address_label,lat,lon,timezone,type
              </code>
            </p>
            <fieldset
              className="geo-import-fields registry-edit-grid"
              disabled={Boolean(busy)}
            >
              <label className="field registry-span">
                Файл CSV
                <input
                  type="file"
                  accept=".csv,text/csv"
                  required
                  onChange={(event) => {
                    clearResult();
                    setFile(event.target.files?.[0]);
                  }}
                />
              </label>
              <label className="field">
                Название источника
                <input
                  value={source.label}
                  onChange={(event) =>
                    updateSource("label", event.target.value)
                  }
                  required
                />
              </label>
              <label className="field">
                Дата актуальности
                <input
                  type="date"
                  value={source.as_of}
                  onChange={(event) =>
                    updateSource("as_of", event.target.value)
                  }
                  required
                />
              </label>
              <label className="field registry-span">
                Ссылка на источник
                <input
                  type="url"
                  value={source.url}
                  onChange={(event) => updateSource("url", event.target.value)}
                  required
                />
              </label>
              <div className="geo-import-actions registry-span">
                <button className="button" type="submit">
                  {busy === "preview" ? "Проверяем файл…" : "Проверить файл"}
                </button>
              </div>
            </fieldset>
          </form>
          {error && (
            <p className="registry-message" data-tone="error" role="alert">
              {error}
            </p>
          )}
          <p className="registry-message" role="status">
            {busy === "preview"
              ? "Проверяем координаты ОПС."
              : busy === "confirm"
                ? "Применяем импорт."
                : applied
                  ? "Импорт завершён."
                  : preview
                    ? "Проверка завершена. Просмотрите результаты по строкам."
                    : ""}
          </p>
          {result && (
            <section
              className="card geo-import-card"
              aria-labelledby="geo-result-heading"
            >
              <ImportPreview result={result} applied={Boolean(applied)} />
              {applied ? (
                <div className="geo-import-actions">
                  <a className="button" href={`/infrastructure-map?${mapQuery}`}>
                    Открыть дорожную карту
                  </a>
                  <a className="button button-subtle" href="/registry">
                    Открыть реестр ОПС
                  </a>
                </div>
              ) : (
                <div className="geo-import-actions">
                  <button
                    className="button"
                    type="button"
                    disabled={
                      Boolean(busy) ||
                      !result.token ||
                      result.counts.blocked > 0
                    }
                    onClick={() => void confirm()}
                  >
                    {busy === "confirm"
                      ? "Применяем импорт…"
                      : "Подтвердить импорт"}
                  </button>
                </div>
              )}
            </section>
          )}
        </div>
      )}
      {access === "denied" && error && (
        <p className="registry-message" data-tone="error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<GeographyImport />);
