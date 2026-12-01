import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { createRoot } from "react-dom/client";
import { SearchableSelect } from "./entity-search";
import { addDays } from "./operations-api";

const resources = {
  electricity: "Электричество",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
const units: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const format = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const percent = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 2, signDisplay: "exceptZero" });
type Resource = keyof typeof resources;
type Selection = {
  office_id: string;
  resource: Resource;
  start: string;
  end: string;
};
type Options = {
  offices: { id: string; name: string; region_id: string }[];
  date_max: string;
};
type Recommendation = {
  id: string;
  action: { summary: string; checks?: string[] };
} & (
  | { status: "needs_measurement" }
  | {
      status: "potential";
      unit: string;
      period: { start: string; end_exclusive: string };
      observation: {
        quantity: string | number;
        baseline: string | number;
        excess: string | number;
        residual_cost_rub: string | number | null;
      };
      hypothesis: string;
    }
);
type WarmDiagnostic = {
  count: number;
  observed: number | string;
  expected: number | string;
  relative_residual: number | string | null;
};
type ObservedDay = { day: string; observed: number | string | null };
type Diagnosis = {
  observed_days?: number;
  analysis: {
    status: "not_applicable" | "unavailable" | "low_confidence" | "available";
    episodes?: unknown[];
    days?: ObservedDay[];
    warm_open_day_diagnostic?: WarmDiagnostic | null;
  };
  recommendations: Recommendation[];
};

async function request<T>(
  path: string,
  body?: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    signal,
    ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || data == null) {
    throw new Error(data?.error || "Сервер не вернул результат диагностики. Повторите загрузку.");
  }
  return data;
}

function isDate(value: string | null): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value + "T00:00:00Z");
  return (
    Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
  );
}

function showPeriod(start: string, endExclusive: string) {
  if (!isDate(start) || !isDate(endExclusive) || start >= endExclusive) return `${start} — ${endExclusive}`;
  const last = addDays(endExclusive, -1);
  const date = (value: string) => new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC" }).format(new Date(`${value}T12:00:00Z`));
  return start === last ? date(start) : `${date(start)} — ${date(last)}`;
}

function initialSelection(options: Options): Selection {
  const params = new URLSearchParams(location.search);
  const office = options.offices.find(
    (item) => item.id === params.get("office_id"),
  );
  const resource = params.get("resource");
  const start = params.get("start");
  const end = params.get("end");
  if (
    office &&
    resource &&
    Object.hasOwn(resources, resource) &&
    isDate(start) &&
    isDate(end)
  ) {
    return { office_id: office.id, resource: resource as Resource, start, end };
  }
  const last = new Date(options.date_max + "T00:00:00Z");
  const quarter = new Date(
    Date.UTC(last.getUTCFullYear(), Math.floor(last.getUTCMonth() / 3) * 3, 1),
  );
  last.setUTCDate(last.getUTCDate() + 1);
  return {
    office_id: office?.id ?? options.offices[0]?.id ?? "",
    resource: "electricity",
    start: quarter.toISOString().slice(0, 10),
    end: last.toISOString().slice(0, 10),
  };
}

function RecommendationCard({
  card,
  selection,
  onError,
}: {
  card: Recommendation;
  selection: Selection;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const episode = card.status === "potential" ? card : null;
  const unit = episode ? (units[episode.unit] ?? episode.unit) : "";
  const reading = episode?.observation;
  const value = (amount: string | number) =>
    `${format.format(Number(amount))} ${unit}`;

  async function register() {
    setBusy(true);
    try {
      const data = await request<{ incident: { id: string } }>(
        "/api/incidents/register",
        {
          ...selection,
          source_mode: "daily",
          recommendation_id: card.id,
        },
      );
      location.assign(
        "/incidents?" + new URLSearchParams({ id: data.incident.id }),
      );
    } catch (error) {
      onError((error as Error).message);
      setBusy(false);
    }
  }

  return (
    <article className="card registry-card">
      <h2>
        {episode ? "Суточный расход выше базы" : "Нужны дополнительные данные"}
      </h2>
      <p>{card.action.summary}</p>
      {episode && reading && (
        <>
          <p>
            {showPeriod(episode.period.start, episode.period.end_exclusive)}
          </p>
          <p>
            Расход {value(reading.quantity)} · база {value(reading.baseline)} ·
            превышение {value(reading.excess)}
          </p>
          <p>
            {reading.residual_cost_rub == null
              ? "Стоимость отклонения неизвестна."
              : `Стоимость отклонения по переменной ставке ${format.format(Number(reading.residual_cost_rub))} ₽.`}
          </p>
          <p>{episode.hypothesis}</p>
        </>
      )}
      <ul>
        {card.action.checks?.map((check) => (
          <li key={check}>{check}</li>
        ))}
      </ul>
      {episode && window.peiCan("operations.create") && (
        <button
          type="button"
          className="button button-subtle"
          disabled={busy}
          onClick={() => void register()}
        >
          Зарегистрировать инцидент
        </button>
      )}
    </article>
  );
}

function Anomalies() {
  const [offices, setOffices] = useState<Options["offices"]>([]);
  const [selection, setSelection] = useState<Selection>({
    office_id: "",
    resource: "electricity",
    start: "",
    end: "",
  });
  const [result, setResult] = useState<{
    cards: Recommendation[];
    diagnostic?: WarmDiagnostic | null;
    observed?: ObservedDay[];
    selection: Selection;
    revision: number;
  }>();
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [canManageRules, setCanManageRules] = useState(false);
  const diagnosisRevision = useRef(0);

  function updateSelection<Key extends keyof Selection>(key: Key, value: Selection[Key]) {
    diagnosisRevision.current += 1;
    setSelection((previous) => ({ ...previous, [key]: value }));
    setResult(undefined);
    setStatus("");
    setFailed(false);
  }

  useEffect(() => {
    if (!selection.office_id) return;
    if (!isDate(selection.start) || !isDate(selection.end) || selection.start >= selection.end) {
      setStatus("Выберите корректный период: конечная дата не может быть раньше начальной.");
      setBusy(false);
      return;
    }
    const controller = new AbortController();
    const revision = ++diagnosisRevision.current;
    setBusy(true);
    setResult(undefined);
    setFailed(false);
    setStatus("Ищем отклонения…");
    const timer = window.setTimeout(diagnose, 350);

    async function diagnose() {
      try {
        const data = await request<Diagnosis>("/api/demo/anomalies", selection, controller.signal);
        if (revision !== diagnosisRevision.current) return;
        const count = data.analysis.episodes?.length ?? 0;
        setStatus(
          (data.observed_days == null ? "" : `Подтверждённых полных дней: ${data.observed_days}. `) + ({
            not_applicable: "Для отделения нет данных по этому ресурсу.",
            unavailable: "Данных для сопоставления нет.",
            low_confidence: "Истории для надёжной оценки недостаточно.",
            available: count
              ? `Обнаружено эпизодов ${count}`
              : "Эпизоды не обнаружены.",
          }[data.analysis.status] || "Диагностика завершена."),
        );
        setResult({ cards: data.recommendations, diagnostic: data.analysis.warm_open_day_diagnostic, observed: data.observed_days == null ? undefined : data.analysis.days, selection, revision });
      } catch (error) {
        if (!controller.signal.aborted && revision === diagnosisRevision.current) {
          setFailed(true);
          setStatus(error instanceof TypeError ? "Нет связи с сервером. Повторите загрузку." : (error as Error).message);
        }
      } finally {
        if (!controller.signal.aborted && revision === diagnosisRevision.current) setBusy(false);
      }
    }

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [selection, attempt]);

  useEffect(() => {
    async function load() {
      try {
        await window.peiSession;
        setCanManageRules(window.peiCan("automation.manage"));
        const options = await request<Options>(
          "/api/demo/anomalies/options",
        );
        setOffices(options.offices);
        setSelection(initialSelection(options));
        if (!options.offices.length) setStatus("В вашей области доступа нет отделений для диагностики.");
      } catch (error) {
        setStatus((error as Error).message);
      }
    }
    void load();
  }, []);

  const diagnostic = result?.diagnostic;
  return (
    <>
      {canManageRules &&
        createPortal(
          <a href="/automation">Правила</a>,
          document.getElementById("anomalies-topbar-links")!,
        )}
      <header className="page-header">
        <div><h1>Суточный перерасход ОПС</h1><p>Сравнение показаний с ожидаемым расходом</p></div>
      </header>
      <section className="card registry-card" aria-busy={busy}>
        <form id="diagnosis-form" className="registry-edit-grid" onSubmit={(event) => event.preventDefault()}>
          <SearchableSelect
            label="Отделение"
            value={selection.office_id}
            disabled={offices.length === 0}
            onChange={(value) => updateSelection("office_id", value)}
            options={offices.map((office) => ({
              value: office.id,
              label: office.name,
              search: office.region_id,
            }))}
          />
          <label className="field">
            Ресурс
            <select
              name="resource"
              value={selection.resource}
              onChange={(event) =>
                updateSelection("resource", event.target.value as Resource)
              }
            >
              {Object.entries(resources).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Начало периода
            <input
              type="date"
              name="start"
              required
              value={selection.start}
              onChange={(event) =>
                updateSelection("start", event.target.value)
              }
            />
          </label>
          <label className="field">
            По дату включительно
            <input
              type="date"
              name="end"
              required
              value={isDate(selection.end) ? addDays(selection.end, -1) : ""}
              onChange={(event) =>
                updateSelection("end", isDate(event.target.value) ? addDays(event.target.value, 1) : "")
              }
            />
          </label>
        </form>
        <p>
          Для рабочих ОПС расчёт использует подтверждённые показания за полные сутки.
          Для демонстрационных ОПС используется синтетический набор.
        </p>
        <div className="registry-actions">
          <p id="diagnosis-status" role={failed ? "alert" : "status"}>{status}</p>
          {failed && <button className="button button-subtle" type="button" onClick={() => setAttempt((value) => value + 1)}>
            Повторить расчёт
          </button>}
        </div>
      </section>
      <div className="diagnosis-content" aria-live="polite">
        {!!result?.observed?.length && <section className="card registry-card">
          <h2>Подтверждённый суточный расход</h2>
          <div className="table-wrap"><table>
            <thead><tr><th scope="col">Дата</th><th scope="col">Расход, {result.selection.resource === "electricity" ? "кВт·ч" : result.selection.resource === "heat" ? "Гкал" : "м³"}</th></tr></thead>
            <tbody>{result.observed.map(({day, observed}) => <tr key={day}>
              <th scope="row">{day}</th><td>{observed == null ? "Нет данных за полные сутки" : format.format(Number(observed))}</td>
            </tr>)}</tbody>
          </table></div>
        </section>}
        {diagnostic && diagnostic.count > 0 && (
          <section className="card registry-card">
            <h2>Электричество в тёплые рабочие дни</h2>
            <p>
              Сопоставимых дней · {diagnostic.count}. Общий расход {format.format(Number(diagnostic.observed))} кВт·ч,
              база {format.format(Number(diagnostic.expected))} кВт·ч.
              {diagnostic.relative_residual != null && ` Отклонение ${percent.format(Number(diagnostic.relative_residual))}.`}
            </p>
            <p>Это справочный показатель по общему вводу. Чтобы проверить работу кондиционера, нужны замеры на его линии и данные о режиме работы.</p>
          </section>
        )}
        {result?.cards.map((card) => (
          <RecommendationCard
            key={card.id}
            card={card}
            selection={result.selection}
            onError={(error) => {
              if (result.revision === diagnosisRevision.current) setStatus(error);
            }}
          />
        ))}
      </div>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<Anomalies />);
