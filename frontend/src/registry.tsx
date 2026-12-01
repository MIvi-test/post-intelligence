import { useRegistryLabels } from "./registry-labels";
import React, { useEffect, useRef, useState } from "react";
import { displayCalendarDate, previousCalendarPeriod } from "./resource-periods";
import { createRoot } from "react-dom/client";
import { OfficeMapPreview } from "./map-preview";
import { SearchableSelect } from "./entity-search";
import { assetNames } from "./asset-names";
import { ScheduleEditor, emptyWeek, type Interval, type Exception } from "./registry-schedule";

declare global {
  interface Window {
    peiSession: Promise<unknown>;
    peiCan: (action: string) => boolean;
  }
}
type Value = string | number | boolean | null;
type GeographySource = { label: string; url: string; as_of: string };
type Coordinates = { lat: string; lon: string; source: GeographySource };
type AddressCandidate = Coordinates & { label: string; token: string };
type Office = {
  id: string;
  version: number;
  dataset_id?: string;
  code: string;
  name: string;
  region_id: string;
  group_id?: string;
  type?: string;
  kind?: string;
  status: string;
  address_label?: string;
  area_m2?: number | null;
  heated_area_m2?: number | null;
  floors?: number | null;
  timezone: string;
  schedule?: string;
  weekly_schedule?: Interval[][] | null;
  schedule_exceptions?: Exception[];
  responsible_role?: string;
  responsible_name?: string;
  responsible_login?: string;
  heating_type?: string;
  lat?: number | null;
  lon?: number | null;
  source_url?: string;
  geography_source?: GeographySource;
  custom_fields?: Record<string, Value>;
  valid_from?: string;
  created_at?: string;
  updated_at?: string;
};
type Field = {
  key: string;
  label: string;
  type: "text" | "number" | "date" | "boolean" | "dictionary";
  dictionary?: string;
  required: boolean;
  archived: boolean;
  default: Value;
};
type Config = {
  groups: { id: string; region_id: string; type: string; name?: string }[];
  regions: { id: string; name: string; timezone: string | null }[];
  fields: Field[];
  dictionaries: {
    key: string;
    label: string;
    options: Record<string, string>;
    option_order?: string[];
  }[];
};
type Detail = { office: Office; history: Office[]; photo_id: string | null; responsible_candidates: string[] };
const regions: Record<string, string> = {
  R01: "Московская область",
  R02: "Ленинградская область",
  R03: "Ярославская область",
  R04: "Архангельская область",
  R05: "Свердловская область",
  R06: "Новосибирская область",
  R07: "Ростовская область",
  R08: "Республика Татарстан",
  R09: "Удмуртская Республика",
  R10: "Краснодарский край",
  "RU-NGR": "Новгородская область",
};
const timezoneCities: Record<string, string> = {
  "Europe/Kaliningrad": "Калининград",
  "Europe/Moscow": "Москва",
  "Europe/Samara": "Самара",
  "Asia/Yekaterinburg": "Екатеринбург",
  "Asia/Omsk": "Омск",
  "Asia/Novosibirsk": "Новосибирск",
  "Asia/Krasnoyarsk": "Красноярск",
  "Asia/Irkutsk": "Иркутск",
  "Asia/Yakutsk": "Якутск",
  "Asia/Vladivostok": "Владивосток",
  "Asia/Magadan": "Магадан",
  "Asia/Kamchatka": "Петропавловск-Камчатский",
};
const knownTimezones = new Set([
  ...Object.keys(timezoneCities),
  ...(typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : []),
]);
const legacyRegionTimezones: Record<string, string> = {
  R05: "Asia/Yekaterinburg", R06: "Asia/Novosibirsk", R09: "Europe/Samara",
};

function timezoneLabel(zone: string, date = new Date()) {
  try {
    const offset = new Intl.DateTimeFormat("ru-RU", {timeZone: zone, timeZoneName: "longOffset"})
      .formatToParts(date).find((part) => part.type === "timeZoneName")?.value;
    return `${offset === "GMT" ? "UTC+00:00" : offset?.replace("GMT", "UTC") ?? "UTC"} — ${timezoneCities[zone] ?? zone}`;
  } catch {
    return zone;
  }
}
const timezoneChoices = [...knownTimezones].map((value) => ({ value, label: timezoneLabel(value) }));

const kinds: Record<string, string> = {
  rural_small: "Малое сельское",
  settlement: "Поселковое",
  urban_medium: "Среднее городское",
  urban_large: "Крупное городское",
  postal_office: "Почтовое отделение",
};
const statuses: Record<string, string> = {
  active: "Работает",
  temporarily_closed: "Временно закрыто",
  archived: "В архиве",
};
const statusHelp: Record<string, string> = {
  active: "Отделение принимает клиентов.",
  temporarily_closed: "Работа приостановлена. Карточка остаётся в реестре.",
  archived: "Отделение снято с учёта. Карточка доступна через фильтр «В архиве».",
};
const heating: Record<string, string> = {
  central: "Центральное",
  electric: "Электрическое",
  gas: "Газовое",
};
const fields: Record<string, string> = {
  code: "Код ОПС",
  name: "Название",
  region_id: "Регион",
  group_id: "Группа",
  type: "Тип",
  status: "Статус",
  address_label: "Адрес",
  area_m2: "Общая площадь, м²",
  heated_area_m2: "Отапливаемая площадь, м²",
  floors: "Этажей",
  timezone: "Часовой пояс",
  schedule: "График работы",
  responsible_role: "Роль ответственного",
  responsible_name: "ФИО ответственного",
  responsible_login: "Учётная запись ответственного",
  heating_type: "Тип отопления",
  lat: "Широта",
  lon: "Долгота",
};
const pageSize = 20;
async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(
    path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      `${data.error || data.detail || "Не удалось выполнить запрос."}${response.status === 409 ? " Заново выберите ОПС перед редактированием." : ""}`,
    );
  return data as T;
}
const defaultComparisonResources = { electricity: "Электричество", heat: "Тепло", water: "Вода", gas: "Газ" };
const comparisonUnits: Record<string, string> = { kWh: "кВт·ч", Gcal: "Гкал", m3: "м³" };
const comparisonNumber = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });

type ComparisonResult = {
  unit: string;
  days: number;
  offices: {
    office_id: string;
    name: string;
    source: "archive" | "ledger";
    status: "available" | "unavailable" | "not_applicable";
    per_square_meter: string | null;
    matched_days: number | null;
    per_visitor: string | null;
    visitor_matched_days: number | null;
  }[];
};

function OfficeComparison({ initialOffice }: { initialOffice?: string }) {
  const comparisonResources = useRegistryLabels("resource_names", defaultComparisonResources);
  const [offices, setOffices] = useState<{ id: string; name: string; code: string }[]>([]);
  const [first, setFirst] = useState(initialOffice ?? "");
  const [second, setSecond] = useState("");
  const [resource, setResource] = useState("electricity");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [report, setReport] = useState<ComparisonResult>();

  useEffect(() => {
    let active = true;
    request<{ offices: typeof offices; archive_end: string }>("/api/registry-comparison/options")
      .then((data) => {
        if (!active) return;
        setOffices(data.offices);
        const defaultRange = previousCalendarPeriod(new Date(`${data.archive_end}T12:00:00`), "month");
        setStart(defaultRange.start);
        setEnd(defaultRange.end);
      })
      .catch((failure) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const choices = offices.map((item) => ({
    value: item.id, label: `${item.name} · ${item.code}`, search: item.id,
  }));
  function edit(set: (value: string) => void, value: string) {
    set(value);
    setReport(undefined);
    setError("");
  }
  async function compare(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setReport(undefined);
    setError("");
    try {
      setReport(await request<ComparisonResult>("/api/registry-comparison", {
        office_ids: [first, second], resource, start, end,
      }));
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className="card registry-card">
    <h2>Сравнение расхода на м² и на посетителя</h2>
    <p>Один ресурс и период для двух ОПС. Для тепла используется отапливаемая площадь, если она указана.</p>
    <form className="registry-edit-grid" onSubmit={compare}>
      <SearchableSelect label="Первое отделение" value={first} options={choices.filter((item) => item.value !== second)}
        disabled={loading || busy} onChange={(value) => edit(setFirst, value)} />
      <SearchableSelect label="Второе отделение" value={second} options={choices.filter((item) => item.value !== first)}
        disabled={loading || busy} onChange={(value) => edit(setSecond, value)} />
      <label className="field">Ресурс<select value={resource} disabled={busy} onChange={(e) => edit(setResource, e.target.value)}>
        {Object.entries(comparisonResources).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label className="field">Начало периода<input required type="date" value={start} disabled={busy} onChange={(e) => edit(setStart, e.target.value)} /></label>
      <label className="field">Конец периода (не включается)<input required type="date" value={end} disabled={busy} onChange={(e) => edit(setEnd, e.target.value)} /></label>
      <div><button className="button button-primary" disabled={loading || busy || !first || !second || first === second}>
        {busy ? "Рассчитываем…" : "Сравнить"}
      </button></div>
    </form>
    {error && <p role="alert">{error}</p>}
    {report && <div className="table-wrap">
      <table>
        <thead><tr>
          <th>Отделение</th>
          <th>Расход на м², {comparisonUnits[report.unit] ?? report.unit}/м²</th>
          <th>Покрытие по площади</th>
          <th>Расход на посетителя, {comparisonUnits[report.unit] ?? report.unit}/пос.</th>
          <th>Дни с расходом и посещаемостью</th>
          <th>Источник</th>
        </tr></thead>
        <tbody>{report.offices.map((row) => <tr key={row.office_id}>
          <th scope="row">{row.name} <small>{row.office_id}</small></th>
          <td>{row.per_square_meter != null ? comparisonNumber.format(Number(row.per_square_meter))
            : row.status === "not_applicable" ? "Ресурс неприменим" : "Нет полной оценки"}</td>
          <td>{row.matched_days == null ? "—" : `${row.matched_days} из ${report.days} дней`}</td>
          <td>{row.per_visitor != null ? comparisonNumber.format(Number(row.per_visitor))
            : row.status === "not_applicable" ? "Ресурс неприменим"
            : row.visitor_matched_days == null ? "Нет данных о посещаемости"
            : row.visitor_matched_days === report.days ? "Нет посещений за период" : "Нет полной оценки"}</td>
          <td>{row.visitor_matched_days == null ? "—" : `${row.visitor_matched_days} из ${report.days} дней`}</td>
          <td>{row.source === "archive" ? "Демоархив" : "Подтверждённый учёт"}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </section>;
}

function OfficePhoto({ office, photoId, editable, onSaved }: {
  office: Office; photoId: string | null; editable: boolean; onSaved: (photoId: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function upload(file: File) {
    if (busy) return;
    if (file.size > 4 * 1024 * 1024) {
      setMessage("Фото должно быть не больше 4 МБ.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error("Не удалось прочитать фото."));
        reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
        reader.readAsDataURL(file);
      });
      const result = await request<{ photo_id: string }>("/api/registry/photo", {
        office_id: office.id, expected_photo_id: photoId, photo_base64: encoded,
      });
      onSaved(result.photo_id);
      setMessage("Фото сохранено.");
    } catch (failure) {
      setMessage((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return <section>
    <h3>Фото отделения</h3>
    {photoId ? <img className="registry-office-photo" loading="lazy"
      src={`/api/registry/${encodeURIComponent(office.id)}/photo/${encodeURIComponent(photoId)}`}
      alt={`Фото отделения «${office.name}»`} /> : <p>Фото ещё не прикреплено.</p>}
    {editable && <label className="field">
      {photoId ? "Заменить фото (JPEG или PNG, до 4 МБ)" : "Прикрепить фото (JPEG или PNG, до 4 МБ)"}
      <input type="file" accept="image/jpeg,image/png" disabled={busy}
        onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) void upload(file); }} />
    </label>}
    {message && <p role="status">{message}</p>}
  </section>;
}

function shown(key: string, office: Office): string {
  if (key === "schedule") return office.weekly_schedule == null
    ? `${office.schedule || "Не указан"} · требует уточнения`
    : office.weekly_schedule.map((day, i) => `${["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][i]}: ${day.length ? day.map(x => `${x.start}–${x.end}${x.next_day ? " (+1 день)" : ""}`).join(", ") : "закрыто"}`).join("; ") + (office.schedule_exceptions?.length ? `; исключений: ${office.schedule_exceptions.length}` : "");
  const value =
    key === "type" ? (office.type ?? office.kind) : office[key as keyof Office];
  if (value == null || value === "") return "—";
  if (key === "region_id") return regions[String(value)] || String(value);
  if (key === "type") return kinds[String(value)] || String(value);
  if (key === "status") return statuses[String(value)] || String(value);
  if (key === "heating_type") return heating[String(value)] || String(value);
  return String(value);
}
function customShown(f: Field, v: Value | undefined, c: Config) {
  if (v == null) return "—";
  if (f.type === "boolean") return v ? "Да" : "Нет";
  if (f.type === "dictionary")
    return (
      c.dictionaries.find((d) => d.key === f.dictionary)?.options[String(v)] ||
      String(v)
    );
  return String(v);
}
function CustomInput({
  field,
  value,
  onChange,
  config,
  required = false,
  label,
}: {
  field: Field;
  value: Value | undefined;
  onChange: (v: string) => void;
  config: Config;
  required?: boolean;
  label?: string;
}) {
  const options =
    field.type === "boolean"
      ? { true: "Да", false: "Нет" }
      : config.dictionaries.find((d) => d.key === field.dictionary)?.options ||
        {};
  return (
    <label className="field">
      {label || field.label}
      {field.type === "boolean" || field.type === "dictionary" ? (
        <select
          required={required}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">—</option>
          {Object.entries(options).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      ) : (
        <input
          required={required}
          type={field.type}
          step={field.type === "number" ? "any" : undefined}
          maxLength={field.type === "text" ? 500 : undefined}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
        />
      )}
    </label>
  );
}
const emptyFilters = {
  query: "",
  region_id: "",
  group_id: "",
  kind: "",
  status: "",
  field: "",
  value: "",
};

const receiptUpload = new URLSearchParams(location.search).get("view") === "receipt-upload";

function initialFilters() {
  const query = new URLSearchParams(location.search);
  return {
    ...emptyFilters,
    query: (query.get("query") ?? "").slice(0, 400),
    region_id: (query.get("region_id") ?? "").trim().slice(0, 120),
    group_id: (query.get("group_id") ?? "").trim().slice(0, 120),
  };
}

const passportSections = {
  overview: "Обзор", consumption: "Учёт и квитанции", meters: "Приборы и тарифы",
  assets: "Оборудование", operations: "Работы и инциденты", finance: "Финансы", history: "История",
};
type PassportSection = keyof typeof passportSections;
type Asset = {
  id: string; type: string; quantity: number | null; installed_at: string | null;
  life_years: number | null; criticality: string; status: string | null;
  last_service_at: string | null; next_service_at: string | null; replacement_cost_rub: number | null;
};
const assetCriticality: Record<string, string> = { low: "Низкая", medium: "Средняя", high: "Высокая" };
const assetStatus: Record<string, string> = {
  active: "Действующее", in_service: "В эксплуатации", failed: "Неисправно", retired: "Списано",
};
const assetCost = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });

const assetDateFormat = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeZone: "UTC" });
function assetDate(value: string | null) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : assetDateFormat.format(parsed);
}

function PassportAssets({ office, names }: { office: Office; names: Record<string, string> }) {
  const [assets, setAssets] = useState<Asset[]>();
  const [failure, setFailure] = useState("");
  useEffect(() => {
    if (!office.dataset_id || office.status === "archived") return;
    let active = true;
    const params = new URLSearchParams({ office_id: office.id });
    request<{ assets: Asset[] }>("/api/demo/infrastructure-map/office?" + params)
      .then(result => { if (active) setAssets(result.assets); })
      .catch(error => { if (active) setFailure((error as Error).message); });
    return () => { active = false; };
  }, [office.id, office.dataset_id, office.status]);
  if (!office.dataset_id || office.status === "archived") return <p>Доступный снимок оборудования отсутствует.</p>;
  if (failure) return <p role="alert">{failure}</p>;
  if (!assets) return <p role="status">Загружаем оборудование…</p>;
  if (!assets.length) return <p>На дату снимка оборудования нет.</p>;
  return <section aria-label="Оборудование отделения">
    <p>Снимок демонстрационного архива · {assets.length} позиций</p>
    <div className="registry-table-wrap"><table className="registry-table">
      <thead><tr>{["Тип", "Количество", "Установлено", "Срок службы, лет", "Состояние", "Критичность",
        "Последнее ТО", "Следующее ТО", "Замена"].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
      <tbody>{assets.map(item => <tr key={item.id}>
        <th scope="row">{names[item.type] ?? item.type}</th>
        <td>{item.quantity ?? "—"}</td><td>{assetDate(item.installed_at)}</td><td>{item.life_years ?? "—"}</td>
        <td>{item.status ? assetStatus[item.status] ?? item.status : "—"}</td>
        <td>{assetCriticality[item.criticality] ?? (item.criticality || "—")}</td>
        <td>{assetDate(item.last_service_at)}</td><td>{assetDate(item.next_service_at)}</td>
        <td>{item.replacement_cost_rub == null ? "—" : assetCost.format(item.replacement_cost_rub)}</td>
      </tr>)}</tbody>
    </table></div>
    <p><a className="button button-subtle" href={"/simulation/office?" + new URLSearchParams({ office_id: office.id })}>Прогноз отказов</a></p>
  </section>;
}

function replacePassportSelection(officeId?: string) {
  const url = new URL(location.href);
  if (officeId) url.searchParams.set("id", officeId);
  else url.searchParams.delete("id");
  history.replaceState(history.state, "", url);
}

function App() {
  const [compareOpen, setCompareOpen] = useState(false);
  const [config, setConfig] = useState<Config>({
      fields: [],
      dictionaries: [],
      groups: [],
      regions: [],
    }),
    [ready, setReady] = useState(false),
    [filters, setFilters] = useState(initialFilters),
    [applied, setApplied] = useState(initialFilters),
    [page, setPage] = useState(0),
    [rows, setRows] = useState<Office[]>([]),
    [listLoaded, setListLoaded] = useState<string | null>(null),
    [listError, setListError] = useState<{ key: string; message: string } | null>(
      null,
    ),
    [total, setTotal] = useState(0),
    [selected, setSelected] = useState<Detail | null>(null),
    [passportSection, setPassportSection] = useState<PassportSection>("overview"),
    [originalDraft, setOriginalDraft] = useState(""),
    [mode, setMode] = useState<"create" | "update" | null>(null),
    [form, setForm] = useState<Record<string, string>>({}),
    [weekly, setWeekly] = useState<Interval[][] | null>(null),
    [exceptions, setExceptions] = useState<Exception[]>([]),
    [custom, setCustom] = useState<Record<string, string>>({}),
    [message, setMessage] = useState(""),
    [cardMessage, setCardMessage] = useState(""),
    [saving, setSaving] = useState(false),
    [coordinates, setCoordinates] = useState<Coordinates | null>(null),
    [coordinateStatus, setCoordinateStatus] = useState(""),
    [manualCoordinates, setManualCoordinates] = useState(false),
    [refresh, setRefresh] = useState(0),
    [permissions, setPermissions] = useState({
      create: false,
      update: false,
      archive: false,
      configure: false,
    });
  const dirty = Boolean(mode && JSON.stringify([form, weekly, exceptions, custom]) !== originalDraft);
  useEffect(() => {
    if (!dirty) return;
    const handleUnload = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", handleUnload);
    return () => window.removeEventListener("beforeunload", handleUnload);
  }, [dirty]);
  const detailRequest = useRef(0);
  const cardHeading = useRef<HTMLHeadingElement>(null);
  const activeOffice = selected?.office.id;
  useEffect(() => {
    if (mode || activeOffice) cardHeading.current?.focus();
  }, [mode, activeOffice]);
  useEffect(() => {
    let active = true;
    (async () => {
      await window.peiSession;
      if (!active) return;
      setPermissions({
        create: window.peiCan("registry.create"),
        update: window.peiCan("registry.update"),
        archive: window.peiCan("registry.archive"),
        configure: window.peiCan("registry.configure"),
      });
      try {
        const c = await request<Config>("/api/registry-configuration");
        if (active) setConfig({ ...c, groups: c.groups ?? [], regions: c.regions ?? [] });
      } catch (e) {
        if (active) setMessage((e as Error).message);
      }
      if (active) setReady(true);
    })();
    return () => {
      active = false;
    };
  }, []);
  const params = new URLSearchParams();
  Object.entries(applied).forEach(([k, v]) => {
    if (v.trim()) params.set(k, v.trim());
  });
  if (applied.status === "archived") params.set("include_archived", "1");
  const exportQuery = params.toString();
  const listKey = JSON.stringify([exportQuery, page, refresh]);
  const showResults = listLoaded === listKey;
  const loadError = listError?.key === listKey ? listError.message : null;
  useEffect(() => {
    if (!ready) return;
    let active = true;
    const query = new URLSearchParams(exportQuery);
    query.set("offset", String(page * pageSize));
    query.set("limit", String(pageSize));
    request<{ offices: Office[]; total: number }>(`/api/registry?${query}`)
      .then((d) => {
        if (!active) return;
        if (page > 0 && page * pageSize >= d.total) {
          setPage(Math.max(0, Math.ceil(d.total / pageSize) - 1));
          return;
        }
        setRows(d.offices);
        setTotal(d.total);
        setListLoaded(listKey);
        setListError(null);
      })
      .catch((e: Error) => {
        if (active) {
          setListLoaded(null);
          setListError({ key: listKey, message: e.message });
        }
      });
    return () => {
      active = false;
    };
  }, [ready, exportQuery, listKey, page]);
  const openOffice = (id: string) => {
    const version = ++detailRequest.current;
    setCardMessage("");
    request<Detail>(`/api/registry/${encodeURIComponent(id)}`)
      .then((d) => {
        if (version === detailRequest.current) {
          setSelected(d);
          replacePassportSelection(d.office.id);
          setPassportSection("overview");
          setMode(null);
        }
      })
      .catch((e) => {
        if (version === detailRequest.current) setCardMessage(e.message);
      });
  };
  useEffect(() => {
    if (ready) {
      const id = new URLSearchParams(location.search).get("id");
      if (id) openOffice(id);
    }
  }, [ready]);
  const apply = (next = filters) => {
    if (next.field && !next.value.trim()) return;
    setPage(0);
    setApplied({ ...next });
    setRefresh((value) => value + 1);
  };
  const setFilter = (key: string, value: string, instant = false) => {
    const next = {
      ...filters,
      [key]: value,
      ...(key === "field" ? { value: "" } : {}),
      ...(key === "region_id" ? { group_id: "" } : {}),
    };
    setFilters(next);
    if (instant) {
      const incomplete = next.field && !next.value.trim();
      apply(incomplete ? { ...next, field: applied.field, value: applied.value } : next);
    }
  };
  const edit = (office?: Office) => {
    if (office?.status === "archived") return;
    detailRequest.current++;
    const defaults: Record<string, string> = {
      region_id: config.regions[0]?.id ?? "R01",
      timezone: config.regions[0]?.timezone ?? "Europe/Moscow",
      status: "active",
      type: "urban_medium",
    };
    const values: Record<string, string> = {};
    Object.keys(fields).forEach((k) => {
      const v = office
        ? k === "type"
          ? (office.type ?? office.kind)
          : office[k as keyof Office]
        : defaults[k];
      values[k] = v == null ? "" : String(v);
    });
    values.source_url = office?.source_url ?? "";
    const week = office ? office.weekly_schedule ?? null : emptyWeek();
    const specialDays = office?.schedule_exceptions ?? [];
    const customValues = Object.fromEntries(config.fields.filter(field => !field.archived)
      .map(field => [field.key, String((office ? office.custom_fields?.[field.key] : field.default) ?? "")]));
    setOriginalDraft(JSON.stringify([values, week, specialDays, customValues]));
    setForm(values);
    setWeekly(week);
    setExceptions(specialDays);
    setCoordinates(null);
    setCoordinateStatus("");
    setManualCoordinates(false);
    setCustom(customValues);
    setMode(office ? "update" : "create");
    setCardMessage("");
  };
  const editedOffice = mode === "update" ? selected?.office : undefined;
  const [addressResults, setAddressResults] = useState<AddressCandidate[]>([]);
  const [addressBusy, setAddressBusy] = useState(false);
  const [chosenAddress, setChosenAddress] = useState<AddressCandidate | null>(null);
  const addressRevision = useRef(0);
  const lookupAddress = form.address_label?.trim() || "";
  const lookupRegion = form.region_id;
  useEffect(() => {
    if (!mode || manualCoordinates || !lookupAddress || (
      lookupAddress === editedOffice?.address_label && lookupRegion === editedOffice.region_id
    )) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      setCoordinateStatus("Ищем адрес в справочнике координат…");
      try {
        const { match } = await request<{ match: Coordinates | null }>("/api/registry/geocode", {
          address_label: lookupAddress,
          region_id: lookupRegion,
          id: editedOffice?.id,
        });
        if (!active) return;
        setCoordinates(match);
        setCoordinateStatus(match ? "Координаты найдены по адресу." : "Адреса нет в справочнике координат. Можно заполнить координаты вручную.");
      } catch {
        if (active) setCoordinateStatus("Справочник координат недоступен. Можно заполнить координаты вручную.");
      }
    }, 350);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [mode, editedOffice, lookupAddress, lookupRegion, manualCoordinates]);

  useEffect(() => {
    addressRevision.current++;
    setAddressResults([]);
    setAddressBusy(false);
    setChosenAddress(null);
  }, [mode, editedOffice?.id, lookupAddress, lookupRegion]);

  async function searchAddress() {
    const revision = ++addressRevision.current;
    setManualCoordinates(true);
    setAddressBusy(true);
    setAddressResults([]);
    setCoordinateStatus("Ищем адрес…");
    try {
      const { configured, candidates } = await request<{ configured: boolean; candidates: AddressCandidate[] }>(
        "/api/registry/geocode", { address_label: lookupAddress, region_id: lookupRegion, id: editedOffice?.id, search: true },
      );
      if (revision !== addressRevision.current) return;
      setAddressResults(candidates);
      setCoordinateStatus(candidates.length ? "Сверьте номер дома и выберите подходящий адрес."
        : configured ? "Точных адресов не найдено. Проверьте улицу и номер дома."
          : "Адресный поиск на сервере не настроен. Можно указать координаты вручную.");
    } catch (error) {
      if (revision === addressRevision.current) setCoordinateStatus((error as Error).message);
    } finally {
      if (revision === addressRevision.current) setAddressBusy(false);
    }
  }

  function changeField(key: string, value: string) {
    if (key === "address_label" || key === "region_id") {
      setCoordinates(null);
      setCoordinateStatus("");
      setManualCoordinates(false);
      setForm((current) => {
        const next = { ...current, [key]: value };
        const original = next.address_label.trim() === editedOffice?.address_label &&
          next.region_id === editedOffice.region_id;
        return { ...next, lat: original ? String(editedOffice.lat ?? "") : "",
          lon: original ? String(editedOffice.lon ?? "") : "",
          ...(key === "region_id" ? { group_id: original ? editedOffice.group_id ?? "" : "",
            responsible_login: value === editedOffice?.region_id ? editedOffice.responsible_login ?? "" : "",
            ...(mode === "create" ? {timezone: config.regions.find((entry) => entry.id === value)?.timezone ?? legacyRegionTimezones[value] ?? current.timezone} : {}) } : {}) };
      });
      return;
    }
    if (key === "lat" || key === "lon") {
      setManualCoordinates(true);
      setChosenAddress(null);
      setForm((current) => ({ ...current, lat: coordinates?.lat ?? current.lat,
        lon: coordinates?.lon ?? current.lon, [key]: value }));
      setCoordinates(null);
      setCoordinateStatus("");
      return;
    }
    setForm((current) => ({ ...current, [key]: value }));
  }
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mode) return;
    const version = ++detailRequest.current;
    const payload: Record<string, unknown> = { ...form };
    payload.weekly_schedule = weekly;
    payload.schedule_exceptions = exceptions;
    if (chosenAddress) payload.geocode_token = chosenAddress.token;
    for (const key of ["area_m2", "heated_area_m2", "floors", "lat", "lon"])
      if (payload[key] === "") payload[key] = null;
    const active = config.fields.filter((f) => !f.archived);
    if (active.length)
      payload.custom_fields = Object.fromEntries(
        active.map((f) => [
          f.key,
          custom[f.key] === ""
            ? null
            : f.type === "boolean"
              ? custom[f.key] === "true"
              : custom[f.key],
        ]),
      );
    if (mode === "update") delete payload.code;
    setSaving(true);
    setCardMessage("");
    try {
      const d = await request<Detail>(
        `/api/registry/${mode}`,
        mode === "create"
          ? payload
          : {
              id: selected?.office.id,
              expected_version: selected?.office.version,
              changes: payload,
            },
      );
      if (version !== detailRequest.current) return;
      setSelected(d);
      replacePassportSelection(d.office.id);
      setPassportSection("overview");
      setMode(null);
      setPage(0);
      if (d.office.status === "archived" && applied.status !== "archived") {
        const next = { ...filters, status: "archived" };
        setFilters(next);
        setApplied(next);
      } else if (
        d.office.status !== "archived" &&
        applied.status === "archived"
      ) {
        const next = { ...filters, status: d.office.status };
        setFilters(next);
        setApplied(next);
      }
      setRefresh((x) => x + 1);
      setCardMessage("Карточка сохранена.");
    } catch (err) {
      if (version === detailRequest.current)
        setCardMessage((err as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const restore = async () => {
    if (!selected || saving || !window.confirm("Восстановить отделение со статусом «Работает»?")) return;
    const version = ++detailRequest.current;
    setSaving(true);
    setCardMessage("");
    try {
      const d = await request<Detail>("/api/registry/update", {
        id: selected.office.id, expected_version: selected.office.version, changes: { status: "active" },
      });
      if (version !== detailRequest.current) return;
      setSelected(d);
      setRefresh((x) => x + 1);
      setCardMessage("Отделение восстановлено. История сохранена.");
    } catch (err) {
      if (version === detailRequest.current) setCardMessage((err as Error).message + " Обновите карточку и повторите действие.");
    } finally { setSaving(false); }
  };
  const regionLabels = config.regions.length
    ? Object.fromEntries(config.regions.map(({ id, name }) => [id, name]))
    : regions;
  const timezoneOptions = form.timezone && !knownTimezones.has(form.timezone)
    ? [{ value: form.timezone, label: timezoneLabel(form.timezone) }, ...timezoneChoices]
    : timezoneChoices;
  const configuredKinds = config.dictionaries.find((entry) => entry.key === "office_types");
  const officeKinds = configuredKinds ? Object.fromEntries(
    (configuredKinds.option_order ?? Object.keys(configuredKinds.options)).map((key) => [key, configuredKinds.options[key]]),
  ) : kinds;
  const configuredGroups = config.dictionaries.find((entry) => entry.key === "office_groups")?.options ?? {};
  const archiveGroups = Object.fromEntries(config.groups.map((group) => [
    group.id, group.name || `${regionLabels[group.region_id] ?? group.region_id} · ${kinds[group.type] ?? group.type}`,
  ]));
  const groupLabels = { ...archiveGroups, ...configuredGroups };
  const formGroups = {
    ...Object.fromEntries(config.groups.filter((group) => group.region_id === form.region_id)
      .map((group) => [group.id, archiveGroups[group.id]])),
    ...configuredGroups,
  };
  const equipmentNames = { ...assetNames, ...config.dictionaries.find((entry) => entry.key === "equipment_types")?.options };
  const responsibleCandidates = editedOffice?.region_id === form.region_id ? selected?.responsible_candidates ?? [] : [];
  const selectOptions: Record<string, Record<string, string>> = {
    region_id: regionLabels, status: statuses, type: officeKinds, group_id: formGroups,
    responsible_login: Object.fromEntries(responsibleCandidates.map((login) => [login, login])),
  };
  const cardValue = (key: string, row: Office) =>
    key === "group_id" && row.group_id ? groupLabels[row.group_id] ?? row.group_id
      : key === "type" && row.type ? officeKinds[row.type] ?? row.type
      : key === "region_id" ? regionLabels[row.region_id] ?? row.region_id
      : key === "timezone" ? timezoneLabel(row.timezone) : shown(key, row);
  const activeFields = config.fields.filter((f) => !f.archived),
    filterField = activeFields.find((f) => f.key === filters.field),
    office = selected?.office;
  const showingList = !office && !mode;
  const officeQuery = office ? new URLSearchParams({ office_id: office.id }) : undefined;
  return (
    <>
      <section className="page-header">
        <div>
          <h1>{receiptUpload && showingList ? "Фото квитанции" : "Отделения связи"}</h1>
          <p>{receiptUpload && showingList ? "Выберите отделение для загрузки фото." : "Карточки отделений и история изменений."}</p>
        </div>
        {showingList && permissions.create && (
          <button className="button button-primary" onClick={() => edit()}>
            Добавить отделение
          </button>
        )}
      </section>
      {!receiptUpload && <p><button className="button button-subtle" type="button" aria-expanded={compareOpen}
        onClick={() => setCompareOpen((open) => !open)}>Сравнить ОПС</button></p>}
      {compareOpen && !receiptUpload && <OfficeComparison key={office?.id ?? "registry"} initialOffice={office?.id} />}
      {showingList && permissions.configure && (
        <p>
          <a className="button button-subtle" href="/registry/settings">
            Настройка полей и справочников
          </a>
        </p>
      )}
      {message && (
        <p className="registry-message" role="status">
          {message}
        </p>
      )}
      <div className="registry-layout">
        {showingList && <section className="card registry-listing">
          <header className="registry-header">
            <h2>Реестр</h2>
            <span className="registry-count" role="status">
              {showResults ? `Результатов: ${total}` : ""}
            </span>
            {showResults && total > 0 && (
              <a
                className="button button-subtle"
                href={`/api/registry-export?${exportQuery}`}
                download
              >
                Скачать выборку CSV
              </a>
            )}
          </header>
          <form
            className="registry-filters"
            onSubmit={(e) => {
              e.preventDefault();
              apply();
            }}
          >
            <label className="field registry-search">
              Поиск по коду, названию или адресу отделения
              <input
                type="search"
                maxLength={400}
                placeholder="Например, ОПС-0142"
                value={filters.query}
                onChange={(e) => setFilter("query", e.target.value)}
              />
            </label>
            <SearchableSelect
              label="Регион"
              value={filters.region_id}
              onChange={(value) => setFilter("region_id", value, true)}
              options={[
                { value: "", label: "Все регионы" },
                ...Object.entries({
                  ...regionLabels,
                  ...Object.fromEntries(
                    [...rows.map((row) => row.region_id), filters.region_id]
                      .filter((id) => id && !Object.hasOwn(regionLabels, id))
                      .map((id) => [id, id]),
                  ),
                }).map(([value, label]) => ({ value, label })),
              ]}
            />
            <SearchableSelect
              label="Группа"
              value={filters.group_id}
              onChange={(value) => setFilter("group_id", value, true)}
              options={[
                { value: "", label: "Все группы" },
                ...Object.entries({
                  ...Object.fromEntries(config.groups.filter((group) => !filters.region_id || group.region_id === filters.region_id)
                    .map((group) => [group.id, archiveGroups[group.id]])),
                  ...configuredGroups,
                  ...(filters.group_id && !groupLabels[filters.group_id] ? { [filters.group_id]: filters.group_id } : {}),
                }).map(([value, label]) => ({ value, label })),
              ]}
            />
            <label className="field">
              Тип
              <select
                value={filters.kind}
                onChange={(e) => setFilter("kind", e.target.value, true)}
              >
                <option value="">Все типы</option>
                {Object.entries({
                  ...officeKinds,
                  ...Object.fromEntries(
                    rows
                      .map((o) => o.type ?? o.kind)
                      .filter((x): x is string => !!x)
                      .map((x) => [x, officeKinds[x] || x]),
                  ),
                }).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              Статус
              <select
                value={filters.status}
                onChange={(e) => setFilter("status", e.target.value, true)}
              >
                <option value="">Кроме архивных</option>
                {Object.entries(statuses).filter(([key]) => !receiptUpload || key !== "archived").map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            {activeFields.length > 0 && (
              <label className="field">
                Дополнительное поле
                <select
                  value={filters.field}
                  onChange={(e) =>
                    setFilter("field", e.target.value, !e.target.value)
                  }
                >
                  <option value="">Все значения</option>
                  {activeFields.map((f) => (
                    <option key={f.key} value={f.key}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {filterField && (
              <CustomInput
                field={filterField}
                value={filters.value}
                onChange={(v) => setFilter("value", v)}
                config={config}
                required
                label="Точное значение"
              />
            )}
            <button className="button button-primary" type="submit">
              Найти
            </button>
            <button
              className="button button-subtle"
              type="button"
              disabled={
                !Object.values(filters).some(Boolean) &&
                !Object.values(applied).some(Boolean)
              }
              onClick={() => {
                setFilters(emptyFilters);
                apply(emptyFilters);
              }}
            >
              Сбросить фильтры
            </button>
          </form>
          {loadError && (
            <div className="registry-message" data-tone="error">
              <p role="alert">{loadError}</p>
              <button
                type="button"
                className="button button-subtle"
                onClick={() => setRefresh((value) => value + 1)}
              >
                Повторить загрузку
              </button>
            </div>
          )}
          {!showResults && !loadError && (
            <p className="registry-empty" role="status">
              Загружаем отделения…
            </p>
          )}
          {showResults && rows.length > 0 && (
            <div className="registry-table-wrap">
              <table className="registry-table">
                <caption className="visually-hidden">
                  Отделения, соответствующие фильтрам
                </caption>
                <thead>
                  <tr>
                    <th>Отделение</th>
                    <th>Регион</th>
                    <th>Статус</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((o) => (
                    <tr key={o.id}>
                      <td>
                        {receiptUpload ? (
                          <a className="registry-office-link"
                            href={`/office-energy?${new URLSearchParams({ office_id: o.id })}#receipt-comparison`}>
                            {o.name}
                          </a>
                        ) : (
                          <button className="registry-office-link" onClick={() => openOffice(o.id)}>
                            {o.name}
                          </button>
                        )}
                        <div className="registry-office-code">{o.code}</div>
                        <small className="registry-office-address">
                          {o.address_label}
                        </small>
                      </td>
                      <td>{regionLabels[o.region_id] || o.region_id}</td>
                      <td>
                        <span className="registry-badge" data-status={o.status}>
                          {statuses[o.status] || o.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {showResults && rows.length === 0 && (
            <p className="registry-empty">
              Подходящих отделений нет. Измените или сбросьте фильтры.
            </p>
          )}
          {showResults && total > pageSize && (
            <nav className="registry-pagination" aria-label="Страницы реестра">
              <button
                className="button button-subtle"
                disabled={page === 0}
                onClick={() => setPage(page - 1)}
              >
                Назад
              </button>
              <span>
                {page + 1} из {Math.ceil(total / pageSize)}
              </span>
              <button
                className="button button-subtle"
                disabled={(page + 1) * pageSize >= total}
                onClick={() => setPage(page + 1)}
              >
                Далее
              </button>
            </nav>
          )}
          {cardMessage && <p className="registry-message" role="alert">{cardMessage}</p>}
        </section>}
        {!showingList && <section className="card registry-card" id="office-card">
          <header className="registry-header">
            <div>
              <h2 ref={cardHeading} tabIndex={-1}>
                {mode === "create"
                  ? "Новое отделение"
                  : mode === "update"
                    ? "Редактирование карточки"
                    : office?.name || "Карточка отделения"}
              </h2>
              {office && (
                <p className="registry-card-meta">
                  {office.code} · версия {office.version}
                </p>
              )}
            </div>
            {office && !mode && <div className="registry-card-actions">
              <button type="button" className="button button-subtle" onClick={() => {
                detailRequest.current++;
                setSelected(null);
                replacePassportSelection();
                setCardMessage("");
              }}>К списку ОПС</button>
              {permissions.update && office.status !== "archived" && <button
                className="button button-subtle"
                onClick={() => edit(office)}
              >
                Редактировать
              </button>}
              {permissions.update && permissions.archive && office.status === "archived" && <button
                type="button" className="button button-subtle" disabled={saving} onClick={restore}
              >Восстановить отделение</button>}
            </div>}
          </header>
          {cardMessage && (
            <p className="registry-message" role="status">
              {cardMessage}
            </p>
          )}
          {office && !mode && <>
              <div className="registry-passport-links">
                <a className="button button-subtle" href={`/copilot?${officeQuery}`}>Спросить помощника</a>
                <a className="button button-subtle" href={`/passport?${officeQuery}`}>QR-паспорт</a>
                {office.status !== "archived" && (office.dataset_id || (office.lat != null && office.lon != null)) &&
                  <a className="button button-subtle" href={`/infrastructure-map?${officeQuery}`}>На карте</a>}
              </div>
              <nav className="registry-passport-sections" aria-label="Разделы паспорта">
                {(Object.entries(passportSections) as [PassportSection, string][]).map(([key, label]) =>
                  <button type="button" className="button button-subtle" key={key}
                    aria-pressed={passportSection === key} onClick={() => setPassportSection(key)}>{label}</button>)}
              </nav>
              {passportSection === "overview" && <>
              <OfficePhoto key={office.id} office={office} photoId={selected?.photo_id ?? null}
                editable={permissions.update && office.status !== "archived"}
                onSaved={(photoId) => setSelected((current) =>
                  current?.office.id === office.id ? { ...current, photo_id: photoId } : current)} />
              {office.status !== "archived" && office.lat != null && office.lon != null &&
                <OfficeMapPreview key={office.id} officeId={office.id} office={office} />}
              <dl className="registry-fields">
                {Object.entries(fields)
                  .filter(([k]) => !["name", "code"].includes(k))
                  .map(([k, label]) => (
                    <div key={k}>
                      <dt>{label}</dt>
                      <dd>{cardValue(k, office)}</dd>
                    </div>
                  ))}
                {office.source_url && (
                  <div><dt>Источник данных</dt><dd><a href={office.source_url} target="_blank" rel="noreferrer">Открыть источник</a></dd></div>
                )}
                {office.geography_source && (
                  <div><dt>Источник координат</dt><dd><a href={office.geography_source.url} target="_blank" rel="noreferrer">{office.geography_source.label}</a> · {displayCalendarDate(office.geography_source.as_of)}</dd></div>
                )}
                {config.fields
                  .filter(
                    (f) => !f.archived || office.custom_fields?.[f.key] != null,
                  )
                  .map((f) => (
                    <div key={f.key}>
                      <dt>
                        {f.label}
                        {f.archived ? " (в архиве)" : ""}
                      </dt>
                      <dd>
                        {customShown(f, office.custom_fields?.[f.key], config)}
                      </dd>
                    </div>
                  ))}
              </dl>
              <p>{statusHelp[office.status]}</p>
              </>}
              {passportSection === "consumption" && (office.dataset_id
                ? <a className="button button-subtle" href={`/resources?${officeQuery}`}>Потребление и расходы</a>
                : office.status !== "archived" ? <a className="button button-subtle" href={`/office-energy?${officeQuery}#receipt-comparison`}>Учёт и сравнение квитанций</a>
                : <p>ОПС архивировано. История карточки доступна в паспорте.</p>)}
              {passportSection === "meters" && (!office.dataset_id && office.status !== "archived"
                ? <a className="button button-subtle" href={`/office-energy?${officeQuery}#meter-configuration`}>Открыть приборы и тарифы</a>
                : <p>Рабочий журнал приборов и тарифов для этой карточки отсутствует.</p>)}
              {passportSection === "assets" && <PassportAssets key={office.id} office={office} names={equipmentNames} />}
              {passportSection === "operations" && <div className="registry-passport-links">
                <a className="button button-subtle" href={`/operations?${officeQuery}`}>Календарь работ ОПС</a>
                <a className="button button-subtle" href={`/incidents?${officeQuery}`}>Инциденты ОПС</a>
              </div>}
              {passportSection === "finance" && <div className="registry-passport-links">
                <a className="button button-subtle" href={`/financial?${officeQuery}&view=charges`}>Начисления ОПС</a>
                <a className="button button-subtle" href={`/financial?${officeQuery}&view=savings`}>Подтверждённая экономия</a>
              </div>}
              {passportSection === "history" && <section className="registry-history" aria-label="История изменений">
                <ol>
                  {[...selected!.history]
                    .sort((a, b) => b.version - a.version)
                    .map((r, i, all) => (
                      <li key={r.version}>
                        <strong>Версия {r.version}</strong>{" "}
                        {(r.valid_from || r.created_at || r.updated_at) && (
                          <time>
                            {new Date(
                              (r.valid_from || r.created_at || r.updated_at)!,
                            ).toLocaleString("ru-RU")}
                          </time>
                        )}
                        {all[i + 1] ? (
                          <>
                            {Object.entries(fields)
                              .filter(
                                ([k]) => cardValue(k, r) !== cardValue(k, all[i + 1]),
                              )
                              .map(([k, label]) => (
                                <p key={k}>
                                  {label} · {cardValue(k, all[i + 1])} →{" "}
                                  {cardValue(k, r)}
                                </p>
                              ))}
                            {(r.source_url ?? "") !== (all[i + 1].source_url ?? "") &&
                              <p>Источник данных · {all[i + 1].source_url || "—"} → {r.source_url || "—"}</p>}
                            {config.fields
                              .filter(
                                (f) =>
                                  customShown(
                                    f,
                                    r.custom_fields?.[f.key],
                                    config,
                                  ) !==
                                  customShown(
                                    f,
                                    all[i + 1].custom_fields?.[f.key],
                                    config,
                                  ),
                              )
                              .map((f) => (
                                <p key={f.key}>
                                  {f.label} ·{" "}
                                  {customShown(
                                    f,
                                    all[i + 1].custom_fields?.[f.key],
                                    config,
                                  )}{" "}
                                  →{" "}
                                  {customShown(
                                    f,
                                    r.custom_fields?.[f.key],
                                    config,
                                  )}
                                </p>
                              ))}
                          </>
                        ) : (
                          <p>
                            {r.dataset_id
                              ? "Исходная карточка из демо-архива."
                              : "Создана карточка."}
                          </p>
                        )}
                      </li>
                    ))}
                </ol>
              </section>}
            </>}
          {mode && (
            <form onSubmit={save}>
              <div className="registry-edit-grid">
                {Object.entries(fields).filter(([key]) => key !== "schedule" && (key !== "responsible_login" || mode === "update")).map(([key, label]) => (
                  key === "timezone" ? <SearchableSelect key={key} label={label}
                    value={form.timezone} options={timezoneOptions} placeholder="Город, UTC-смещение или код IANA"
                    onChange={(value) => changeField(key, value)} /> : <label className="field" key={key}>
                    {label}
                    {selectOptions[key] ? (
                      <select
                        required={key !== "group_id" && key !== "responsible_login"}
                        value={form[key] || ""}
                        onChange={(e) => changeField(key, e.target.value)}
                      >
                        {key === "group_id" && <option value="">Без группы</option>}
                        {key === "responsible_login" && <option value="">Без учётной записи</option>}
                        {form[key] && !selectOptions[key][form[key]] &&
                          <option value={form[key]}>{groupLabels[form[key]] ?? form[key]}</option>}
                        {Object.entries(selectOptions[key]).map(([k, v]) => (
                          <option key={k} value={k}>
                            {v}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        value={((key === "lat" || key === "lon") ? coordinates?.[key] : undefined) ?? form[key] ?? ""}
                        onChange={(e) => changeField(key, e.target.value)}
                        disabled={key === "code" && mode === "update"}
                        required={["code", "name", "type", "timezone"].includes(
                          key,
                        )}
                        type={
                          [
                            "area_m2",
                            "heated_area_m2",
                            "floors",
                            "lat",
                            "lon",
                          ].includes(key)
                            ? "number"
                            : "text"
                        }
                        step={
                          key === "floors"
                            ? "1"
                            : [
                                  "area_m2",
                                  "heated_area_m2",
                                  "lat",
                                  "lon",
                                ].includes(key)
                              ? "any"
                              : undefined
                        }
                        min={
                          key === "floors"
                            ? 1
                            : ["area_m2", "heated_area_m2"].includes(key)
                              ? 0
                              : key === "lat"
                                ? -90
                                : key === "lon"
                                  ? -180
                                  : undefined
                        }
                        max={
                          key === "lat" ? 90 : key === "lon" ? 180 : undefined
                        }
                        list={key === "heating_type" ? "known-heating" : undefined}
                      />
                    )}
                    {key === "status" && <small>{statusHelp[form.status]}</small>}
                  </label>
                ))}
                <label className="field">
                  Ссылка на источник данных
                  <input type="url" maxLength={500} placeholder="https://…" value={form.source_url ?? ""}
                    onChange={(e) => changeField("source_url", e.target.value)} />
                  <small>Укажите ссылку на документ, по которому заполнили карточку.</small>
                </label>
                <datalist id="known-heating">
                  {Object.entries(heating).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </datalist>
              </div>
              <ScheduleEditor week={weekly} exceptions={exceptions} legacy={form.schedule || ""} change={(w, e) => {setWeekly(w); setExceptions(e);}} />
              {coordinateStatus && <p role="status">{coordinateStatus} {coordinates &&
                <a href={coordinates.source.url} target="_blank" rel="noreferrer">{coordinates.source.label}</a>}</p>}
              <button type="button" className="button" disabled={!lookupRegion || lookupAddress.length < 5 || addressBusy}
                onClick={() => void searchAddress()}>Найти координаты по адресу</button>
              {addressResults.length > 0 && <ul aria-label="Найденные адреса">{addressResults.map((candidate) => (
                <li key={candidate.token}><button type="button" className="button" onClick={() => {
                  setCoordinates(candidate);
                  setChosenAddress(candidate);
                  setManualCoordinates(true);
                  setAddressResults([]);
                  setCoordinateStatus("Координаты будут сохранены с карточкой.");
                }}>{candidate.label}</button></li>
              ))}</ul>}
              {activeFields.length > 0 && (
                <fieldset>
                  <legend>Дополнительные поля</legend>
                  <div className="registry-edit-grid">
                    {activeFields.map((f) => (
                      <CustomInput
                        key={f.key}
                        field={f}
                        config={config}
                        value={custom[f.key]}
                        required={f.required}
                        onChange={(v) => setCustom({ ...custom, [f.key]: v })}
                      />
                    ))}
                  </div>
                </fieldset>
              )}
              <div className="registry-card-actions">
                <button
                  type="button"
                  className="button button-subtle"
                  onClick={() => {
                    if (dirty && !window.confirm("Закрыть форму без сохранения изменений?")) return;
                    detailRequest.current++;
                    setMode(null);
                    setCardMessage("");
                  }}
                >
                  Отмена
                </button>
                <button className="button button-primary" disabled={saving}>
                  Сохранить
                </button>
              </div>
            </form>
          )}
        </section>}
      </div>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
