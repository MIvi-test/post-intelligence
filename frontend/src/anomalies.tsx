import { type FormEvent, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { createRoot } from "react-dom/client";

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
type Options = { offices: { id: string; name: string }[]; date_max: string };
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
type Diagnosis = {
  analysis: {
    status: "not_applicable" | "unavailable" | "low_confidence" | "available";
    episodes?: unknown[];
    warm_open_day_diagnostic?: WarmDiagnostic | null;
  };
  recommendations: Recommendation[];
};

async function request<T>(
  path: string,
  body?: Record<string, unknown>,
): Promise<T> {
  const response = await fetch(
    path,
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

function isDate(value: string | null): value is string {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value + "T00:00:00Z");
  return (
    Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value
  );
}

function initialSelection(options: Options): {
  selection: Selection;
  run: boolean;
} {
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
    return {
      selection: {
        office_id: office.id,
        resource: resource as Resource,
        start,
        end,
      },
      run: true,
    };
  }
  const last = new Date(options.date_max + "T00:00:00Z");
  const quarter = new Date(
    Date.UTC(last.getUTCFullYear(), Math.floor(last.getUTCMonth() / 3) * 3, 1),
  );
  last.setUTCDate(last.getUTCDate() + 1);
  return {
    selection: {
      office_id: options.offices[0]?.id ?? "",
      resource: "electricity",
      start: quarter.toISOString().slice(0, 10),
      end: last.toISOString().slice(0, 10),
    },
    run: false,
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
            {episode.period.start} — {episode.period.end_exclusive} (конец не
            включается)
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
    selection: Selection;
    revision: number;
  }>();
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [canManageRules, setCanManageRules] = useState(false);
  const diagnosisRevision = useRef(0);

  function updateSelection<Key extends keyof Selection>(key: Key, value: Selection[Key]) {
    diagnosisRevision.current += 1;
    setSelection((previous) => ({ ...previous, [key]: value }));
    setResult(undefined);
    setStatus("");
    setBusy(false);
  }

  async function diagnose(selected: Selection) {
    const revision = ++diagnosisRevision.current;
    setBusy(true);
    setResult(undefined);
    setStatus("Ищем отклонения…");
    try {
      const data = await request<Diagnosis>("/api/demo/anomalies", selected);
      if (revision !== diagnosisRevision.current) return;
      const count = data.analysis.episodes?.length ?? 0;
      setStatus(
        {
          not_applicable: "В архиве для отделения нет этого ресурса.",
          unavailable: "Данных для сопоставления нет.",
          low_confidence: "Истории для надёжной оценки недостаточно.",
          available: count
            ? `Обнаружено эпизодов ${count}`
            : "Эпизоды не обнаружены.",
        }[data.analysis.status],
      );
      setResult({
        cards: data.recommendations,
        diagnostic: data.analysis.warm_open_day_diagnostic,
        selection: selected,
        revision,
      });
    } catch (error) {
      if (revision === diagnosisRevision.current) setStatus((error as Error).message);
    } finally {
      if (revision === diagnosisRevision.current) setBusy(false);
    }
  }

  useEffect(() => {
    async function load() {
      try {
        await window.peiSession;
        setCanManageRules(window.peiCan("automation.manage"));
        const options = await request<Options>(
          "/api/demo/simulation/office/options",
        );
        const initial = initialSelection(options);
        setOffices(options.offices);
        setSelection(initial.selection);
        if (initial.run) await diagnose(initial.selection);
      } catch (error) {
        setStatus((error as Error).message);
      }
    }
    void load();
  }, []);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!busy) void diagnose(selection);
  }

  const diagnostic = result?.diagnostic;
  return (
    <>
      {canManageRules &&
        createPortal(
          <a href="/automation">Правила</a>,
          document.getElementById("anomalies-topbar-links")!,
        )}
      <h1>Суточный перерасход ОПС</h1>
      <section className="card registry-card">
        <form
          id="diagnosis-form"
          className="registry-edit-grid"
          onSubmit={submit}
        >
          <label className="field">
            Отделение
            <select
              name="office_id"
              required
              value={selection.office_id}
              onChange={(event) =>
                updateSelection("office_id", event.target.value)
              }
            >
              {offices.map((office) => (
                <option key={office.id} value={office.id}>
                  {office.name}
                </option>
              ))}
            </select>
          </label>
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
            Конец периода (не включается)
            <input
              type="date"
              name="end"
              required
              value={selection.end}
              onChange={(event) =>
                updateSelection("end", event.target.value)
              }
            />
          </label>
          <div>
            <button
              className="button button-primary"
              disabled={busy || offices.length === 0}
            >
              Проверить
            </button>
          </div>
        </form>
        <p>
          Расчёт использует суточные данные синтетического архива и историю до
          начала выбранного периода.
        </p>
        <p id="diagnosis-status" role="status">
          {status}
        </p>
      </section>
      <div className="diagnosis-content" aria-live="polite">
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
