import { useRegistryLabels } from "./registry-labels";
import React, { useEffect, useRef, useState } from "react";
import { displayCalendarDate } from "./resource-periods";
import { createRoot } from "react-dom/client";

const params = new URLSearchParams(location.search);
const officeId = params.get("office_id");
const api = "/api/office-energy";
const defaultResources: Record<string, string> = {
  electricity: "Электричество",
  heat: "Тепло",
  water: "Вода",
  gas: "Газ",
};
const receiptUnits: Record<string, string> = { electricity: "kWh", heat: "Gcal", water: "m3", gas: "m3" };
const units: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const number = (v: string | number | null, unit = "") =>
  v == null
    ? "нет данных"
    : `${Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 6 })} ${unit}`;
type Meter = {
  id: string;
  resource: string;
  serial: string;
  unit: string;
  removed_at: string | null;
};
type Ledger = {
  name: string;
  timezone: string;
  meters: Meter[];
  tariffs: {
    resource: string;
    start: string;
    end: string;
    rate: string;
    unit: string;
    version: number;
  }[];
  archive_receipt?: boolean;
  receipt_resources?: string[];
  can_configure: boolean;
  can_import: boolean;
  can_approve: boolean;
};
type Batch = {
  batch_id: string;
  status: string;
  can_confirm: boolean;
  candidates: number;
  applied: number;
  rows: { measured_at: string; value: string; unit: string }[];
  issues: { line: number; message: string }[];
};
type Receipt = {
  inputs: {
    resource: string;
    start: string;
    end: string;
    quantity: string;
    amount_rub: string;
    amount_basis: string;
    supplier?: string;
    vat_basis?: string;
    fixed_charge_rub?: string | null;
  };
  comparison: {
    unit: string;
    quantity: string | null;
    quantity_delta: string | null;
    variable_charge_rub: string | null;
    amount_delta_rub: string | null;
    amount_delta_percent?: string | null;
    calculated_vat_basis?: string;
    amount_comparison_unavailable?: string | null;
    estimated: boolean;
  };
};
type Candidate = { value: string; confidence: number };
type ReceiptFields = {
  resource: string;
  quantity: string;
  start: string;
  end: string;
  amount_rub: string;
  amount_basis: string;
  supplier: string;
  vat_basis: string;
  fixed_charge_rub: string;
};
async function request<T>(
  path: string,
  body?: Record<string, unknown>,
): Promise<T> {
  const response = await fetch(
    path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...body, office_id: officeId }),
        },
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error || "Не удалось выполнить запрос.");
  return data as T;
}
function readUpload(file: File, maxMb = 6): Promise<string> {
  if (file.size > maxMb * 1024 * 1024)
    return Promise.reject(new Error(`Файл должен быть не больше ${maxMb} МБ.`));
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Не удалось прочитать файл."));
    reader.readAsDataURL(file);
  });
}
function PhotoPreview({ file, label }: { file: File; label: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setVisible(false);
    if (file.size <= 4 * 1024 * 1024) {
      createImageBitmap(file)
        .then((image) => {
          const target = canvas.current;
          if (!cancelled && target) {
            const scale = Math.min(
              1,
              420 / Math.max(image.width, image.height),
            );
            target.width = Math.max(1, Math.round(image.width * scale));
            target.height = Math.max(1, Math.round(image.height * scale));
            target
              .getContext("2d")
              ?.drawImage(image, 0, 0, target.width, target.height);
            setVisible(true);
          }
          image.close();
        })
        .catch(() => {});
    }
    return () => {
      cancelled = true;
    };
  }, [file]);

  return (
    <canvas
      ref={canvas}
      className={visible ? "receipt-preview" : undefined}
      role="img"
      aria-label={label}
      hidden={!visible}
    />
  );
}

function formValues(data: FormData): Record<string, FormDataEntryValue> {
  const result: Record<string, FormDataEntryValue> = {};
  data.forEach((value, key) => {
    result[key] = value;
  });
  return result;
}
function meterName(m: Meter, labels: Record<string, string>) {
  return `${labels[m.resource] || m.resource} · ${m.serial} · ${units[m.unit] || m.unit}${m.removed_at ? " · снят" : ""}`;
}
function ResourceSelect({
  name,
  labels,
  values,
  value,
  onChange,
}: {
  name: string;
  labels: Record<string, string>;
  values: string[];
  value?: string;
  onChange?: (value: string) => void;
}) {
  return (
    <select
      name={name}
      required
      value={value}
      onChange={onChange ? (e) => onChange(e.target.value) : undefined}
    >
      {[...Object.keys(labels).filter((code) => values.includes(code)), ...values.filter((code) => !Object.hasOwn(labels, code))].map((v) => (
        <option key={v} value={v}>
          {labels[v] || v}
        </option>
      ))}
    </select>
  );
}
function MeterSelect({
  meters,
  labels,
  value,
  onChange,
}: {
  meters: Meter[];
  labels: Record<string, string>;
  value?: string;
  onChange?: (value: string) => void;
}) {
  return (
    <select
      name="meter_id"
      required
      value={value}
      onChange={onChange ? (e) => onChange(e.target.value) : undefined}
    >
      {meters.map((m) => (
        <option key={m.id} value={m.id}>
          {meterName(m, labels)}
        </option>
      ))}
    </select>
  );
}
function Vat() {
  return (
    <label className="field">
      НДС
      <select name="vat_included">
        <option value="">Не указан</option>
        <option value="true">Включён</option>
        <option value="false">Без НДС</option>
      </select>
    </label>
  );
}
function TariffFields() {
  return (
    <>
      <label className="field">
        Начало тарифа
        <input name="tariff_start" type="date" required />
      </label>
      <label className="field">
        Окончание тарифа (не включается)
        <input name="tariff_end" type="date" required />
      </label>
      <label className="field">
        Ставка, ₽ за единицу
        <input
          name="rate"
          type="number"
          min="0"
          max="100000"
          step="0.000001"
          required
        />
      </label>
      <Vat />
    </>
  );
}
function Form({
  children,
  onSubmit,
}: {
  children: React.ReactNode;
  onSubmit: (data: FormData) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="registry-edit-grid"
      onSubmit={async (e) => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        setBusy(true);
        try {
          await onSubmit(data);
        } finally {
          setBusy(false);
        }
      }}
    >
      <fieldset disabled={busy} style={{ display: "contents" }}>
        {children}
      </fieldset>
    </form>
  );
}
function App() {
  const resources = useRegistryLabels("resource_names", defaultResources);
  const [ledger, setLedger] = useState<Ledger | null>(null),
    [message, setMessage] = useState(""),
    [batch, setBatch] = useState<Batch | null>(null),
    [calculation, setCalculation] = useState<string[]>([]),
    [receipts, setReceipts] = useState<Receipt[]>([]),
    [receiptStatus, setReceiptStatus] = useState(""),
    [receiptOcrStatus, setReceiptOcrStatus] = useState("");
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [receiptOpen, setReceiptOpen] = useState(location.hash === "#receipt-comparison");
  const [meterId, setMeterId] = useState(""),
    [reading, setReading] = useState(""),
    [photo, setPhoto] = useState<File | null>(null),
    [candidates, setCandidates] = useState<Candidate[]>([]),
    [candidateMeter, setCandidateMeter] = useState(""),
    [meterOcrStatus, setMeterOcrStatus] = useState(""),
    [meterBusy, setMeterBusy] = useState(false);
  const [receiptPhoto, setReceiptPhoto] = useState<File | null>(null),
    [receiptBusy, setReceiptBusy] = useState(false),
    [confirmed, setConfirmed] = useState(false),
    [receiptSource, setReceiptSource] = useState("manual");
  const [receipt, setReceipt] = useState<ReceiptFields>({
    resource: params.get("resource") ?? "",
    quantity: "",
    start: params.get("start") ?? "",
    end: params.get("end") ?? "",
    amount_rub: "",
    amount_basis: "",
    supplier: "",
    vat_basis: "unknown",
    fixed_charge_rub: "",
  });
  const receiptVersion = useRef(0),
    receiptRequestId = useRef<string | undefined>(undefined),
    meterOcrVersion = useRef(0),
    receiptPhotoRef = useRef<File | null>(null),
    meterRef = useRef("");
  const configured = Array.from(
      new Set(ledger?.meters.map((m) => m.resource) || []),
    ),
    available = Object.keys(resources).filter((r) => !configured.includes(r));
  const receiptResources = ledger?.receipt_resources ?? configured;
  const receiptUnit = (resource: string) =>
    ledger?.meters.find((meter) => meter.resource === resource)?.unit ?? receiptUnits[resource];
  useEffect(() => {
    if (!officeId) {
      setMessage("Выберите отделение в реестре.");
      return;
    }
    request<Ledger>(`${api}?${new URLSearchParams({ office_id: officeId })}`)
      .then(setLedger)
      .catch((e) => setMessage(e.message));
  }, []);
  useEffect(() => {
    if (!ledger) return;
    if (!ledger.meters.some((m) => m.id === meterId)) {
      const id = ledger.meters[0]?.id || "";
      setMeterId(id);
      meterRef.current = id;
      resetMeterRecognition();
    }
    if (!receiptResources.includes(receipt.resource))
      setReceipt((r) => ({ ...r, resource: receiptResources[0] || "" }));
    if (receiptResources.length) loadReceipts();
    else if (!ledger.can_configure)
      setMessage("Для отделения ещё требуется настроить счётчик и тариф.");
  }, [ledger]);
  useEffect(() => {
    const target = location.hash.slice(1);
    if (ledger && (target === "receipt-comparison" || target === "meter-configuration")) {
      document.getElementById(target)?.scrollIntoView();
    }
  }, [ledger]);
  async function loadReceipts() {
    try {
      const result = await request<{ receipts: Receipt[] }>(
        `${api}/receipts?${new URLSearchParams({ office_id: officeId! })}`,
      );
      setReceipts(result.receipts);
    } catch (e) {
      setReceiptStatus((e as Error).message);
    }
  }
  function resetConfirmation() {
    receiptVersion.current++;
    receiptRequestId.current = undefined;
    setConfirmed(false);
    setReceiptStatus("");
  }
  function updateReceipt<K extends keyof ReceiptFields>(
    key: K,
    value: ReceiptFields[K],
  ) {
    resetConfirmation();
    setReceipt((r) => ({ ...r, [key]: value }));
  }
  async function submit(path: string, data: FormData, success: string) {
    setMessage("");
    try {
      const payload: Record<string, unknown> = formValues(data);
      if ("vat_included" in payload)
        payload.vat_included =
          payload.vat_included === "" ? null : payload.vat_included === "true";
      setLedger(await request<Ledger>(`${api}/${path}`, payload));
      setMessage(success);
    } catch (e) {
      setMessage((e as Error).message);
    }
  }
  async function preview(data: Record<string, unknown>) {
    setBatch(null);
    setMessage("");
    try {
      setBatch(await request<Batch>(`${api}/preview`, data));
    } catch (e) {
      setMessage((e as Error).message);
    }
  }
  function resetMeterRecognition() {
    meterOcrVersion.current += 1;
    setCandidates([]);
    setMeterOcrStatus("");
    setMeterBusy(false);
  }
  async function recognizeMeter() {
    if (!photo || !meterId) return;
    const version = ++meterOcrVersion.current;
    setMeterBusy(true);
    setCandidates([]);
    setMeterOcrStatus("Распознаём показание…");
    try {
      const result = await request<{ candidates: Candidate[] }>(`${api}/ocr`, {
        meter_id: meterId,
        content_base64: await readUpload(photo, 4),
      });
      if (version !== meterOcrVersion.current) return;
      setCandidateMeter(meterId);
      setCandidates(result.candidates);
      setMeterOcrStatus(
        result.candidates.length
          ? "Сверьте число с фото и выберите подходящее."
          : "Число не распознано. Обрежьте фото или введите число вручную.",
      );
    } catch (e) {
      if (version === meterOcrVersion.current) setMeterOcrStatus((e as Error).message);
    } finally {
      if (version === meterOcrVersion.current) setMeterBusy(false);
    }
  }
  async function recognizeReceipt() {
    if (!receiptPhoto || !ledger) return;
    const file = receiptPhoto,
      version = receiptVersion.current;
    setReceiptBusy(true);
    setReceiptOcrStatus("Распознаём квитанцию…");
    try {
      const result = await request<{
        candidates: Partial<ReceiptFields> & { unit?: string | null };
        missing: string[];
      }>(`${api}/receipt-ocr`, { content_base64: await readUpload(file, 4) });
      if (receiptPhotoRef.current !== file) return;
      if (version !== receiptVersion.current) {
        setReceiptOcrStatus(
          "Форма изменилась во время распознавания. Повторите распознавание или продолжите вручную.",
        );
        return;
      }
      resetConfirmation();
      const c = result.candidates;
      const matches = receiptResources.filter((resource) => receiptUnit(resource) === c.unit);
      setReceipt((r) => ({
        ...r,
        start: c.start ?? r.start,
        end: c.end ?? r.end,
        quantity: c.quantity ?? "",
        amount_rub: c.amount_rub ?? "",
        amount_basis: c.amount_basis ?? "",
        resource: matches.length === 1 ? matches[0] : r.resource,
      }));
      setReceiptSource(
        Object.values(c).some((v) => v != null) ? "ocr" : "manual",
      );
      setReceiptOcrStatus(
        `Сверьте предложенные значения с квитанцией. ${result.missing.length ? `Введите вручную ${result.missing.join(", ")}. ` : ""}${c.unit && matches.length !== 1 ? `Проверьте ресурс. Распознана единица ${units[c.unit] || c.unit}.` : ""}`,
      );
    } catch (e) {
      if (receiptPhotoRef.current === file)
        setReceiptOcrStatus((e as Error).message);
    } finally {
      setReceiptBusy(false);
    }
  }
  async function saveReceipt() {
    setReceiptBusy(true);
    setReceiptStatus("Сравниваем с начислением…");
    try {
      receiptRequestId.current ??= Array.from(
        crypto.getRandomValues(new Uint8Array(16)),
        (v) => v.toString(16).padStart(2, "0"),
      ).join("");
      await request(`${api}/receipt-compare`, {
        ...receipt,
        confirmed,
        source: receiptSource,
        request_id: receiptRequestId.current,
      });
      setConfirmed(false);
      setReceiptStatus("Сверка сохранена.");
      await loadReceipts();
    } catch (e) {
      setReceiptStatus((e as Error).message);
    } finally {
      setReceiptBusy(false);
    }
  }
  return (
    <>
      <section className="page-header">
        <div>
          <h1>{ledger?.archive_receipt ? "Сверка квитанций" : "Учёт ресурсов"}</h1>
          <p>{ledger && `${ledger.name} · ${ledger.timezone}`}</p>
          {!ledger?.archive_receipt && receiptResources.length > 0 && (ledger?.can_import || ledger?.can_approve) &&
            <p><a href="#receipt-comparison" onClick={() => setReceiptOpen(true)}>Внести фактические расходы по квитанции</a></p>}
        </div>
        <a
          className="button button-subtle"
          href={
            officeId && params.get("from") === "resources"
              ? `/resources?${new URLSearchParams({ office_id: officeId, resource: params.get("resource") ?? "", start: params.get("start") ?? "", end: params.get("end") ?? "" })}#reading-import`
              : officeId
              ? `/registry?${new URLSearchParams({ id: officeId })}`
              : "/registry"
          }
        >
          {params.get("from") === "resources" ? "← К потреблению и расходам" : "← К реестру ОПС"}
        </a>
      </section>
      <p className="registry-message" role="status">
        {message}
      </p>
      {ledger && available.length > 0 && ledger.can_configure && (
        <section className="card registry-card" id="meter-configuration">
          <h2>Счётчик и тариф</h2>
          <Form
            onSubmit={(d) =>
              submit("configure", d, "Счётчик и тариф сохранены.")
            }
          >
            <label className="field">
              Ресурс
              <ResourceSelect labels={resources} name="resource" values={available} />
            </label>
            <label className="field">
              Серийный номер
              <input name="serial" required maxLength={80} />
            </label>
            <label className="field">
              Дата установки
              <input name="installed_at" type="date" required />
            </label>
            <TariffFields />
            <div>
              <button className="button button-primary">Сохранить</button>
            </div>
          </Form>
        </section>
      )}
      {ledger && configured.length > 0 && ledger.can_configure && (
        <section className="card registry-card">
          <h2>Смена прибора и тарифа</h2>
          <Form
            onSubmit={(d) =>
              submit(
                "replace",
                d,
                "Новый счётчик сохранён. Внесите граничные показания обоих приборов.",
              )
            }
          >
            <label className="field">
              Действующий счётчик
              <MeterSelect
                labels={resources}
                meters={ledger.meters.filter((m) => !m.removed_at)}
              />
            </label>
            <label className="field">
              Серийный номер нового счётчика
              <input name="serial" required maxLength={80} />
            </label>
            <label className="field">
              Дата замены
              <input name="installed_at" type="date" required />
            </label>
            <div>
              <button className="button button-subtle">Заменить счётчик</button>
            </div>
          </Form>
          <Form onSubmit={(d) => submit("tariff", d, "Новый тариф сохранён.")}>
            <label className="field">
              Ресурс
              <ResourceSelect labels={resources} name="resource" values={configured} />
            </label>
            <TariffFields />
            <div>
              <button className="button button-subtle">
                Сохранить новый тариф
              </button>
            </div>
          </Form>
        </section>
      )}
      {ledger && configured.length > 0 && (
        <>
          <section className="card registry-card">
            <h2>Показания</h2>
            <ul>
              {ledger.meters.map((m) => (
                <li key={m.id}>
                  {meterName(m, resources)} · {m.id}
                </li>
              ))}
            </ul>
            <details>
              <summary>Периоды тарифов</summary>
              <ul>
                {ledger.tariffs.map((t, i) => (
                  <li key={i}>
                    {resources[t.resource]} ·{" "}
                    {new Date(t.start).toLocaleDateString("ru-RU", {
                      timeZone: ledger.timezone,
                    })}{" "}
                    —{" "}
                    {new Date(t.end).toLocaleDateString("ru-RU", {
                      timeZone: ledger.timezone,
                    })}{" "}
                    · {number(t.rate, `₽/${units[t.unit] || t.unit}`)} · версия{" "}
                    {t.version}
                  </li>
                ))}
              </ul>
            </details>
            {ledger.can_import && (
              <>
                <h3>Внести показание вручную</h3>
                <p>Укажите накопительное показание и местное время его снятия. Проверьте и подтвердите запись, чтобы она вошла в расчёт.</p>
                <Form
                  onSubmit={async (d) => {
                    const m = ledger.meters.find(
                      (m) => m.id === d.get("meter_id"),
                    );
                    if (m)
                      await preview({
                        readings: [{ ...formValues(d), unit: m.unit }],
                      });
                  }}
                >
                  <label className="field">
                    Счётчик
                    <MeterSelect
                      labels={resources}
                      meters={ledger.meters}
                      value={meterId}
                      onChange={(v) => {
                        setMeterId(v);
                        meterRef.current = v;
                        resetMeterRecognition();
                      }}
                    />
                  </label>
                  <label className="field">
                    Момент измерения
                    <input name="measured_at" type="datetime-local" required />
                  </label>
                  <label className="field">
                    Показание
                    <input
                      name="value"
                      type="number"
                      min="0"
                      step="any"
                      required
                      value={reading}
                      onChange={(e) => setReading(e.target.value)}
                    />
                  </label>
                  <div>
                    <button className="button button-subtle">
                      Проверить показание
                    </button>
                  </div>
                </Form>
                <Form
                  onSubmit={async (d) => {
                    try {
                      const file = d.get("file") as File;
                      await preview({
                        file: {
                          name: file.name,
                          content_base64: await readUpload(file),
                        },
                      });
                    } catch (e) {
                      setMessage((e as Error).message);
                    }
                  }}
                >
                  <label className="field">
                    CSV или XLSX
                    <input
                      name="file"
                      type="file"
                      accept=".csv,.xlsx"
                      required
                    />
                  </label>
                  <div>
                    <button className="button button-subtle">
                      Проверить файл
                    </button>
                  </div>
                </Form>
                <p>
                  Столбцы файла <code>meter_id,measured_at,value,unit</code>.
                  При замене внесите последнее показание старого и начальное
                  нового счётчика на границе замены.
                </p>
                {batch && (
                  <section>
                    <h3>Проверка партии</h3>
                    <ul>
                      <li>
                        {batch.status === "preview"
                          ? `Новых показаний ${batch.candidates}`
                          : batch.status === "blocked"
                            ? "Партия не принята. Исправьте ошибки."
                            : "Партия уже обработана."}
                      </li>
                      {batch.status === "preview" &&
                        batch.candidates > 0 &&
                        !ledger.can_approve && (
                          <li>
                            Подтверждение доступно пользователю с правом
                            подтверждения, загрузившему партию.
                          </li>
                        )}
                      {batch.rows.map((r, i) => (
                        <li key={i}>
                          {displayCalendarDate(r.measured_at)} · {r.value} {units[r.unit] || r.unit}
                        </li>
                      ))}
                      {batch.issues.map((issue, i) => (
                        <li key={i}>
                          Строка {issue.line} ·{" "}
                          {issue.message === "duplicate reading"
                            ? "Показание уже учтено"
                            : issue.message}
                        </li>
                      ))}
                    </ul>
                    {batch.can_confirm && ledger.can_approve && (
                      <button
                        className="button button-primary"
                        disabled={confirmBusy}
                        onClick={async () => {
                          setConfirmBusy(true);
                          try {
                            const result = await request<Batch>(
                              `${api}/confirm`,
                              { batch_id: batch.batch_id },
                            );
                            setBatch(result);
                            if (result.status !== "blocked")
                              setMessage(
                                `Подтверждено показаний: ${result.applied}`,
                              );
                          } catch (e) {
                            setMessage((e as Error).message);
                          } finally {
                            setConfirmBusy(false);
                          }
                        }}
                      >
                        Подтвердить
                      </button>
                    )}
                  </section>
                )}
              </>
            )}
          </section>
          <section className="card registry-card">
            <h2>Начисление</h2>
            <a href={`/anomalies?office_id=${encodeURIComponent(officeId ?? "")}`}>Суточная диагностика подтверждённых показаний</a>
            <Form
              onSubmit={async (d) => {
                setCalculation([]);
                try {
                  const result = await request<{
                    resources: {
                      resource: string;
                      quantity: string | null;
                      unit: string;
                      variable_charge_rub: string | null;
                      estimated: boolean;
                    }[];
                  }>(`${api}/calculate`, formValues(d));
                  setCalculation(
                    result.resources.map(
                      (r) =>
                        `${resources[r.resource]} · ${r.quantity === null ? "недостаточно показаний" : number(r.quantity, units[r.unit])} · ${r.variable_charge_rub === null ? "начисление недоступно" : number(r.variable_charge_rub, "₽")}${r.estimated ? " · оценка" : ""}`,
                    ),
                  );
                } catch (e) {
                  setMessage((e as Error).message);
                }
              }}
            >
              <label className="field">
                Начало периода
                <input name="start" type="date" required />
              </label>
              <label className="field">
                Конец периода (не включается)
                <input name="end" type="date" required />
              </label>
              <div>
                <button className="button button-primary">Рассчитать</button>
              </div>
            </Form>
            {ledger.can_import && (
              <details>
                <summary>Распознать показание с фото</summary>
                <p>
                  Выберите счётчик в форме выше. На фото должна быть только
                  строка показания. Сверьте предложенное число с фотографией.
                </p>
                <label className="field">
                  Фото JPEG или PNG до 4 МБ
                  <input
                    type="file"
                    accept="image/jpeg,image/png"
                    onChange={(e) => {
                      setPhoto(e.target.files?.[0] || null);
                      resetMeterRecognition();
                    }}
                  />
                </label>
                {photo && (
                  <PhotoPreview file={photo} label="Фото строки показания" />
                )}
                <button
                  className="button button-subtle"
                  disabled={!photo || !meterId || meterBusy}
                  onClick={recognizeMeter}
                >
                  Распознать
                </button>
                <p role="status">{meterOcrStatus}</p>
                <ul aria-live="polite">
                  {candidates.map((c, i) => (
                    <li key={i}>
                      <button
                        className="button button-subtle"
                        onClick={() => {
                          if (meterRef.current !== candidateMeter) {
                            setMeterOcrStatus(
                              "Счётчик изменился. Повторите распознавание.",
                            );
                            return;
                          }
                          setReading(c.value);
                          setMeterOcrStatus(
                            "Проверьте число и дату, затем отправьте показание на проверку партии.",
                          );
                        }}
                      >
                        Использовать {c.value} · OCR {c.confidence}%
                      </button>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <ul role="status">
              {calculation.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          </section>
        </>
      )}
      {ledger && receiptResources.length > 0 && (
          <section className="card registry-card" id="receipt-comparison">
            <h2>Сверка квитанций</h2>
            {ledger.archive_receipt && <p>Начисления для сравнения берутся из синтетического демоархива.</p>}
            {!ledger.can_import && !ledger.can_approve && <p>Для загрузки фото требуется право на импорт.</p>}
            {(ledger.can_import || ledger.can_approve) && (
              <details open={receiptOpen} onToggle={(event) => setReceiptOpen(event.currentTarget.open)}>
                <summary>Загрузить фото или ввести квитанцию вручную</summary>
                {!ledger.can_approve && <p>Для сохранения сверки требуется право на подтверждение.</p>}
                <p>
                  Загрузите фото страницы с периодом, объёмом и суммой или
                  введите данные вручную.
                </p>
                <label className="field">
                  Фото квитанции JPEG или PNG до 4 МБ
                  <input
                    type="file"
                    accept="image/jpeg,image/png"
                    onChange={(e) => {
                      const f = e.target.files?.[0] || null;
                      receiptPhotoRef.current = f;
                      setReceiptPhoto(f);
                      resetConfirmation();
                      setReceipt((r) => ({
                        ...r,
                        start: params.get("start") ?? "",
                        end: params.get("end") ?? "",
                        quantity: "",
                        amount_rub: "",
                        amount_basis: "",
                      }));
                      setReceiptSource("manual");
                      setReceiptOcrStatus("");
                    }}
                  />
                </label>
                {receiptPhoto && (
                  <PhotoPreview
                    file={receiptPhoto}
                    label="Выбранное фото квитанции"
                  />
                )}
                <button
                  className="button button-subtle"
                  disabled={!receiptPhoto || receiptBusy}
                  onClick={recognizeReceipt}
                >
                  Распознать квитанцию
                </button>
                <p role="status">{receiptOcrStatus}</p>
                <form
                  className="registry-edit-grid"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void saveReceipt();
                  }}
                >
                  <label className="field">
                    Ресурс
                    <ResourceSelect
                      labels={resources}
                      name="resource"
                      values={receiptResources}
                      value={receipt.resource}
                      onChange={(v) => updateReceipt("resource", v)}
                    />
                  </label>
                  <label className="field">
                    Объём,{" "}
                    {units[receiptUnit(receipt.resource)]}
                    <input
                      type="number"
                      min="0"
                      max="999999999999"
                      step="0.000001"
                      required
                      value={receipt.quantity}
                      onChange={(e) =>
                        updateReceipt("quantity", e.target.value)
                      }
                    />
                  </label>
                  {(["start", "end"] as const).map((k) => (
                    <label className="field" key={k}>
                      {k === "start"
                        ? "Начало периода"
                        : "Конец периода (не включается)"}
                      <input
                        type="date"
                        required
                        value={receipt[k]}
                        onChange={(e) => updateReceipt(k, e.target.value)}
                      />
                    </label>
                  ))}
                  <label className="field">
                    Сумма в квитанции, ₽
                    <input
                      type="number"
                      min="0"
                      max="999999999999"
                      step="0.01"
                      required
                      value={receipt.amount_rub}
                      onChange={(e) =>
                        updateReceipt("amount_rub", e.target.value)
                      }
                    />
                  </label>
                  <label className="field">
                    Вид суммы
                    <select
                      required
                      value={receipt.amount_basis}
                      onChange={(e) =>
                        updateReceipt("amount_basis", e.target.value)
                      }
                    >
                      <option value="">Выберите вид суммы</option>
                      <option value="variable">
                        Переменное начисление за ресурс
                      </option>
                      <option value="total">Общая сумма к оплате</option>
                    </select>
                  </label>
                  <label className="field">Поставщик (необязательно)
                    <input maxLength={160} value={receipt.supplier} onChange={(e) => updateReceipt("supplier", e.target.value)} />
                  </label>
                  <label className="field">НДС в сумме квитанции
                    <select value={receipt.vat_basis} onChange={(e) => updateReceipt("vat_basis", e.target.value)}>
                      <option value="unknown">Неизвестно</option><option value="included">Включён</option><option value="excluded">Без НДС</option>
                    </select>
                  </label>
                  <label className="field">Постоянное начисление, ₽ (справочно)
                    <input type="number" min="0" max="999999999999" step="0.01" value={receipt.fixed_charge_rub} onChange={(e) => updateReceipt("fixed_charge_rub", e.target.value)} />
                  </label>
                  <p className="registry-span">
                    Для сравнения в рублях используйте начисление за тот же
                    ресурс и по той же основе НДС. Общая сумма к оплате
                    сохраняется справочно. Постоянное начисление не добавляется к расчётной переменной сумме. Для разницы в рублях основы НДС должны быть известны и совпадать.
                  </p>
                  {ledger.can_approve && (
                    <>
                      <label className="registry-span">
                        <input
                          type="checkbox"
                          required
                          checked={confirmed}
                          onChange={(e) => setConfirmed(e.target.checked)}
                        />{" "}
                        Я сверил период, объём и сумму с квитанцией
                      </label>
                      <div>
                        <button
                          className="button button-primary"
                          disabled={receiptBusy}
                        >
                          Сравнить и сохранить
                        </button>
                      </div>
                    </>
                  )}
                </form>
                <p role="status">{receiptStatus}</p>
              </details>
            )}
            <h3>Последние сверки</h3>
            <ul>
              {receipts.map(({ inputs, comparison }, i) => (
                <li key={i}>
                  <strong>
                    {resources[inputs.resource]} · {displayCalendarDate(inputs.start)} — {displayCalendarDate(inputs.end)}
                  </strong>
                  {inputs.supplier && <p>Поставщик: {inputs.supplier}</p>}
                  {inputs.fixed_charge_rub != null && <p>Постоянное начисление по квитанции: {number(inputs.fixed_charge_rub, "₽")} (справочно)</p>}
                  <p>
                    Объём по квитанции{" "}
                    {number(inputs.quantity, units[comparison.unit])} · расчёт{" "}
                    {number(comparison.quantity, units[comparison.unit])} ·
                    разница{" "}
                    {number(comparison.quantity_delta, units[comparison.unit])}
                  </p>
                  <p>
                    Сумма по квитанции {number(inputs.amount_rub, "₽")} ·
                    переменное начисление{" "}
                    {number(comparison.variable_charge_rub, "₽")}
                    {comparison.estimated ? " (оценка)" : ""} ·{" "}
                    {comparison.amount_comparison_unavailable ? ({ total_amount: "общая сумма сохранена справочно", calculation_unavailable: "нет полного расчёта", vat_unknown: "основа НДС неизвестна", vat_mismatch: "основы НДС различаются" } as Record<string, string>)[comparison.amount_comparison_unavailable] : `разница ${number(comparison.amount_delta_rub, "₽")}${comparison.amount_delta_percent != null ? ` (${comparison.amount_delta_percent}% от расчёта)` : ""}`}
                  </p>
                  {inputs.vat_basis && <p>НДС квитанции: {({ included: "включён", excluded: "без НДС", unknown: "неизвестно" } as Record<string, string>)[inputs.vat_basis]} · НДС тарифа: {({ included: "включён", excluded: "без НДС", unknown: "неизвестно" } as Record<string, string>)[comparison.calculated_vat_basis ?? "unknown"]}</p>}
                </li>
              ))}
            </ul>
            {!receipts.length && (
              <p role="status">{receiptStatus || "Сверок ещё нет."}</p>
            )}
          </section>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
