import { useEffect, useRef, useState, type FormEvent } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { DispatchLayout } from "./dispatch-layout";

type RouteCase = "reference" | "archive" | "incidents";
type Step = {
  label: string;
  node: string;
  arrival_hours: number;
  completion_hours: number;
  arrival_deadline_hours: number | null;
  completion_deadline_hours: number | null;
  completion_target_hours: number | null;
  travel_hours: number;
  distance_km: number;
  loss_rub: number;
  penalty_rub: number;
};
type Plan = {
  distance_km: number;
  travel_hours: number;
  restoration_hours: number;
  loss_rub: number;
  travel_cost_rub: number;
  penalty_rub: number;
  total_cost_rub: number;
  steps: Step[];
};
type Crew = { id: string; name: string; start_office_id: string; scope_type: "group" | "region"; scope_value: string; region_id: string };
type Result = {
  status: string;
  crew?: Crew;
  service_area?: { type: "group" | "region"; value: string; region_id: string };
  map?: { points: { id: string; lat: number; lon: number }[]; tile_url: string | null; plans: Record<string, { geometry?: { coordinates: [number, number][] }; source?: { label: string }; unavailable?: string }> };
  assignment_plan_id?: string;
  assignment_unavailable?: string;
  model_version: string;
  crew_id: string;
  feasible_orders: number;
  evaluated_orders: number;
  source: { label: string; id: string; plan_start?: string; notes?: string[] };
  inputs: { crew: { shift_end_hours?: number | null } };
  plans: { shortest: Plan | null; economic: Plan | null };
  savings_rub: number | null;
  unassigned: { id: string; label: string; reasons: string[] }[];
};
type Status = { text: string; error?: boolean };
const query = new URLSearchParams(location.search);
const incidentIds = query.getAll("incident_id");
const startOfficeId = query.get("start_office_id");
const incidentsAvailable = Boolean(incidentIds.length && startOfficeId);

const hour = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 4 });
const rub = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const distance = new Intl.NumberFormat("ru-RU");
const metrics = [
  ["distance_km", "Расстояние, км", distance],
  ["travel_hours", "Время в пути, ч", hour],
  ["restoration_hours", "Время до завершения всех работ, ч", hour],
  ["loss_rub", "Потери, ₽", rub],
  ["travel_cost_rub", "Стоимость поездок, ₽", rub],
  ["penalty_rub", "Штрафы, ₽", rub],
  ["total_cost_rub", "Общая стоимость, ₽", rub],
] as const;
const stepHeaders = ["Порядок и работа", "Узел", "Прибытие, ч", "Завершение, ч", "Сроки, ч", "Поездка, ч", "Расстояние, км", "Потери, ₽", "Штраф, ₽"];

function format(value: number | null, formatter: Intl.NumberFormat) {
  return value == null ? "н/д" : formatter.format(value);
}

function StepsTable({ id, label, steps }: { id: string; label: string; steps: Step[] }) {
  return <div className="table-wrap lab-table" tabIndex={0} aria-label={label}><table>
    <thead><tr>{stepHeaders.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
    <tbody id={id}>
      {steps.map((step, index) => {
        const deadlines = [
          ["прибытие", step.arrival_deadline_hours],
          ["завершение", step.completion_deadline_hours],
          ["целевое завершение", step.completion_target_hours],
        ] as const;
        return <tr key={index}>
          <th scope="row">{index + 1}. {step.label}</th>
          <td>{step.node}</td><td>{format(step.arrival_hours, hour)}</td><td>{format(step.completion_hours, hour)}</td>
          <td>{deadlines.flatMap(([name, limit]) => limit == null ? [] : [`${name} до ${hour.format(limit)}`]).join(" · ") || "—"}</td>
          <td>{format(step.travel_hours, hour)}</td><td>{format(step.distance_km, distance)}</td>
          <td>{format(step.loss_rub, rub)}</td><td>{format(step.penalty_rub, rub)}</td>
        </tr>;
      })}
    </tbody>
  </table></div>;
}

type Assignment = { assignee: string; works: { id: string; office_id: string; title: string; planned_day: string }[] };

function ConfirmAssignment({ planId, crew }: { planId: string; crew: Crew }) {
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = new FormData(event.currentTarget);
    setPending(true);
    setMessage("Подтверждаем назначение…");
    try {
      const response = await fetch("/api/demo/navigation/assign", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_id: planId, choice: fields.get("choice"), assignee: crew.name }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error || "Не удалось назначить работы.");
      setAssignment(data);
      setMessage("Назначение подтверждено.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось получить ответ. Повторите подтверждение с теми же данными.");
    } finally { setPending(false); }
  }
  return <section aria-label="Назначение маршрута">
    <h3 className="lab-subheading">Подтверждение назначения</h3>
    {!assignment && <form className="lab-form" onSubmit={confirm}>
      <label className="field">Выбранный план<select name="choice" disabled={pending}>
        <option value="shortest">Кратчайший маршрут</option>
        <option value="economic">Минимум затрат</option>
      </select></label>
      <p>Исполнитель: {crew.name}. Территория: {crew.scope_value}.</p>
      <p className="lab-details">Подтверждение назначит все работы выбранного плана одному исполнителю. Расчёт действителен 15 минут; изменившиеся или уже назначенные работы требуют нового расчёта.</p>
      <button className="button button-primary" type="submit" disabled={pending}>Подтвердить назначение</button>
    </form>}
    <p role="status">{message}</p>
    {assignment && <><p>Исполнитель: {assignment.assignee}</p><ol>{assignment.works.map((work) =>
      <li key={work.id}><a href={`/operations?${new URLSearchParams({ office_id: work.office_id, work_id: work.id, planned_day: work.planned_day })}`}>{work.title}</a></li>
    )}</ol></>}
  </section>;
}

function RouteMap({ data }: { data: NonNullable<Result["map"]> }) {
  const ref = useRef<HTMLDivElement>(null);
  const [choice, setChoice] = useState("shortest");
  useEffect(() => {
    if (!ref.current || !data.points.length) return;
    const map = L.map(ref.current);
    if (data.tile_url) L.tileLayer(data.tile_url, { attribution: "© OpenStreetMap contributors" }).addTo(map);
    const bounds = L.latLngBounds(data.points.map((p) => [p.lat, p.lon] as [number, number]));
    data.points.forEach((p) => L.circleMarker([p.lat, p.lon], { radius: 6 }).bindPopup(p.id).addTo(map));
    const geometry = data.plans[choice]?.geometry;
    if (geometry) {
      const line = L.polyline(geometry.coordinates.map(([lon, lat]) => [lat, lon]), { color: "#1768ac", weight: 4 }).addTo(map);
      bounds.extend(line.getBounds());
    }
    if (bounds.isValid()) map.fitBounds(bounds, { padding: [25, 25], maxZoom: 13 });
    return () => { map.remove(); };
  }, [data, choice]);
  const selected = data.plans[choice];
  return <section aria-label="Карта планируемого маршрута">
    <h3 className="lab-subheading">Карта планируемого маршрута</h3>
    <p>Это план выезда, а не фактическое движение или GPS бригады. Порядок и время рассчитаны по оценочным расстояниям; дорожная линия построена отдельно.</p>
    <label className="field">План на карте<select value={choice} onChange={(event) => setChoice(event.target.value)}><option value="shortest">Кратчайший</option><option value="economic">Минимум затрат</option></select></label>
    {!data.tile_url && <p>Подложка карты не настроена; показаны координаты отделений и доступная дорожная линия.</p>}
    <p role="status">{selected?.unavailable ? `Дорожная линия недоступна: ${selected.unavailable}` : `Дорожная линия: ${selected?.source?.label ?? "нет данных"}.`}</p>
    <div ref={ref} style={{ height: 360, background: "#e8edf0" }} aria-label="Карта с отделениями и планируемым дорожным маршрутом" />
  </section>;
}

function NavigationResult({ result }: { result: Result }) {
  const { source, inputs, plans } = result;
  const { shortest, economic } = plans;
  const feasible = result.status === "succeeded" && shortest && economic;
  const shiftEnd = inputs.crew.shift_end_hours;
  const notes = source.notes?.length ? source.notes : ["Дополнительные допущения источника не указаны."];
  const unassigned = result.unassigned.map((job) => `${job.id} · ${job.label}: ${job.reasons.join("; ") || "причина не указана"}`);
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "pei-navigation-simulation.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <>
    {result.service_area && <p>Территория бригады: {result.service_area.type === "group" ? "группа" : "область"} {result.service_area.value} · область {result.service_area.region_id}.</p>}
    {result.map && <RouteMap data={result.map} />}
    <p id="navigation-versions" className="lab-details">Источник: {source.label} ({source.id}) · Модель: {result.model_version}</p>
    <p id="navigation-context" className="lab-details">
      Бригада {result.crew_id}. Допустимо {result.feasible_orders} из {result.evaluated_orders} проверенных порядков.
      {source.plan_start && ` Начало планирования: ${source.plan_start}.`}
      {shiftEnd != null && ` Доступность бригады до ${hour.format(shiftEnd)} ч от начала расчёта.`}
    </p>
    <ul id="navigation-notes">{notes.map((note, index) => <li key={index}>{note}</li>)}</ul>
    <p id="navigation-outcome" role="status">{feasible
      ? `Разница в пользу маршрута с минимумом затрат — ${format(result.savings_rub, rub)} ₽.`
      : "Нет допустимого плана. Проверьте причины ниже и рассмотрите эскалацию или привлечение дополнительной бригады."}</p>
    <div id="navigation-plans" hidden={!feasible}>
      {feasible && <>
        <h3 className="lab-subheading">Сравнение маршрутов</h3>
        <div className="table-wrap lab-table" tabIndex={0} aria-label="Сравнение маршрутов"><table>
          <thead><tr><th scope="col">Показатель</th><th scope="col">Кратчайший</th><th scope="col">Минимум затрат</th></tr></thead>
          <tbody id="navigation-metrics">{metrics.map(([key, label, formatter]) => <tr key={key}>
            <th scope="row">{label}</th><td>{format(shortest[key], formatter)}</td><td>{format(economic[key], formatter)}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="lab-details">Время прибытия и завершения указано в часах от начала планирования. Завершение включает ремонт.</p>
        <h3 className="lab-subheading">Кратчайший маршрут</h3>
        <StepsTable id="navigation-shortest" label="Работы кратчайшего маршрута" steps={shortest.steps} />
        <h3 className="lab-subheading">Маршрут с минимумом затрат</h3>
        <StepsTable id="navigation-economic" label="Работы экономического маршрута" steps={economic.steps} />
      </>}
    </div>
    {feasible && result.crew && result.assignment_plan_id && /^[a-f0-9]{32}$/.test(result.assignment_plan_id) &&
      <ConfirmAssignment key={result.assignment_plan_id} planId={result.assignment_plan_id} crew={result.crew} />}
    {feasible && result.assignment_unavailable && <p role="status">{result.assignment_unavailable}</p>}
    <h3 className="lab-subheading">Нераспределённые работы и причины</h3>
    <ul id="navigation-unassigned">{(unassigned.length ? unassigned : ["Нераспределённых работ нет."]).map((work) => <li key={work}>{work}</li>)}</ul>
    <div className="lab-actions"><button id="navigation-export" className="button button-subtle" type="button" onClick={download}>
      Скачать входы и результаты (JSON)
    </button></div>
  </>;
}

function Navigation() {
  const [crews, setCrews] = useState<Crew[]>([]);
  const [crewId, setCrewId] = useState("");
  const [newCrewName, setNewCrewName] = useState("");
  const [newCrewScope, setNewCrewScope] = useState<"group" | "region">("group");
  const [routeCase, setRouteCase] = useState<RouteCase>(incidentsAvailable ? "incidents" : "reference");
  const [archiveAvailable, setArchiveAvailable] = useState(false);
  const [optionsText, setOptionsText] = useState("Проверяем доступность архивного набора…");
  const [status, setStatus] = useState<Status>({ text: "Ещё не запускалось" });
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<Result | null>(null);

  useEffect(() => {
    fetch("/api/demo/navigation/options")
      .then(async (response) => {
        if (!response.ok) throw new Error("options unavailable");
        const { archive_available, crews: availableCrews } = await response.json();
        const local = (availableCrews as Crew[]).filter((crew) => crew.start_office_id === startOfficeId);
        setCrews(local);
        setCrewId(local[0]?.id ?? "");
        setArchiveAvailable(Boolean(archive_available));
        setOptionsText(archive_available ? "" : "Для архивного маршрута нужен доступ ко всем трём ОПС.");
      })
      .catch(() => setOptionsText("Не удалось проверить доступность архивного набора."));
  }, []);

  async function createCrew() {
    if (pending || !newCrewName.trim()) return;
    setPending(true);
    try {
      const response = await fetch("/api/demo/navigation", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ case: "create_crew", name: newCrewName, scope_type: newCrewScope, start_office_id: startOfficeId }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error || "Не удалось сохранить бригаду.");
      setCrews((current) => [...current, data]);
      setCrewId(data.id);
      setNewCrewName("");
      setStatus({ text: "Бригада и территория сохранены." });
    } catch (error) { setStatus({ error: true, text: error instanceof Error ? error.message : "Не удалось сохранить бригаду." }); }
    finally { setPending(false); }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = event.currentTarget.elements;
    const input = (name: string) => fields.namedItem(name) as HTMLInputElement;
    const payload: Record<string, unknown> = { case: routeCase };
    if (routeCase === "reference") {
      payload.speed_kmh = input("speed_kmh").valueAsNumber;
      payload.loss_d = input("loss_d").valueAsNumber;
      const shift = input("shift_hours");
      if (shift.value !== "") payload.shift_hours = shift.valueAsNumber;
    } else if (routeCase === "incidents") {
      payload.incident_ids = incidentIds;
      payload.start_office_id = startOfficeId;
      payload.crew_id = crewId;
    }
    setPending(true);
    setResult(null);
    setStatus({ text: "Идёт расчёт…" });
    try {
      const response = await fetch("/api/demo/navigation", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json();
      if (!response.ok) {
        setStatus({ error: true, text: data?.error || "Расчёт завершился ошибкой." });
        return;
      }
      setResult(data);
      setStatus({ text: "Расчёт завершён." });
    } catch {
      setStatus({ error: true, text: "Не удалось получить результат. Повторите расчёт." });
    } finally {
      setPending(false);
    }
  }

  const hideReference = routeCase !== "reference";
  return <DispatchLayout lab title="Маршрут бригады" description="Сравнение кратчайшего маршрута и маршрута с учётом потерь до восстановления.">
    <section className="card lab-card" aria-labelledby="input-title">
      <h2 id="input-title">Параметры расчёта</h2>
      <p className="lab-details">Расчёт начинается с базы и заканчивается после последней работы. Эталон использует расстояния по прямой на условной плоскости. Результат служит предложением диспетчеру.</p>
      <form className="lab-form" id="navigation-form" onSubmit={submit} onChange={() => {
        if (!result) return;
        setResult(null);
        setStatus({ text: "Параметры изменились. Запустите новый расчёт." });
      }}>
        <label className="field">Набор данных<select name="case" disabled={pending} value={routeCase}
          onChange={(event) => setRouteCase(event.target.value as RouteCase)}>
          <option value="reference">Эталонный пример</option>
          <option value="archive" disabled={!archiveAvailable}>Архивный набор</option>
          {incidentsAvailable && <option value="incidents">Выезды из реестра инцидентов</option>}
        </select></label>
        {routeCase === "incidents" && <>
          <label className="field">Бригада<select name="crew_id" required value={crewId} disabled={pending} onChange={(event) => setCrewId(event.target.value)}>
            <option value="">Выберите бригаду</option>
            {crews.map((crew) => <option key={crew.id} value={crew.id}>{crew.name} · {crew.scope_type === "group" ? "группа" : "область"} {crew.scope_value}</option>)}
          </select></label>
          <details><summary>Добавить бригаду для выбранной базы</summary>
            <p>Укажите известную бригаду и её постоянную территорию. Доступность проверяет диспетчер.</p>
            <label className="field">Название<input value={newCrewName} maxLength={120} disabled={pending} onChange={(event) => setNewCrewName(event.target.value)} /></label>
            <label className="field">Территория базы<select value={newCrewScope} disabled={pending} onChange={(event) => setNewCrewScope(event.target.value as "group" | "region")}><option value="group">Группа</option><option value="region">Область</option></select></label>
            <button type="button" className="button button-subtle" disabled={pending || !newCrewName.trim()} onClick={createCrew}>Сохранить бригаду</button>
          </details>
          <p>Все выбранные выезды должны входить в территорию бригады по текущему реестру.</p>
        </>}
        <label className="field" data-reference-field hidden={hideReference}>Скорость, км/ч
          <input name="speed_kmh" type="number" min="1" max="150" step="any" defaultValue="30" required disabled={hideReference || pending} />
        </label>
        <label className="field" data-reference-field hidden={hideReference}>Потери D, ₽/ч
          <input name="loss_d" type="number" min="0" max="1000000" step="any" defaultValue="5000" required disabled={hideReference || pending} />
        </label>
        <label className="field" data-reference-field hidden={hideReference}>Лимит смены, ч (необязательно)
          <input name="shift_hours" type="number" min="0" max="24" step="any" disabled={hideReference || pending} />
        </label>
        <button className="button button-primary" type="submit" disabled={pending}>Рассчитать</button>
      </form>
      <p id="navigation-options" className="lab-details" role="status">{optionsText}</p>
      <p id="navigation-status" className="import-status lab-status" role="status" data-tone={status.error ? "error" : undefined}>{status.text}</p>
    </section>
    <section id="navigation-results" className="card lab-card" aria-labelledby="result-title" hidden={!result}>
      <h2 id="result-title">Результат расчёта</h2>
      {result && <NavigationResult result={result} />}
    </section>
  </DispatchLayout>;
}

const root = createRoot(document.getElementById("root")!);
flushSync(() => root.render(<Navigation />));
