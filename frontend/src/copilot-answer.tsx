import { useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { OfficeMapPreview } from "./map-preview";
import { answerMode, fallbackMessage, resources, showPeriod, showValue, topics, type Evidence, type Exchange, type Office, type Recommendation } from "./copilot-data";

const views = { answer: "Ответ", sources: "Источники", calculations: "Расчёты" };
type View = keyof typeof views;
const tabs = Object.keys(views) as View[];
const followUps = {
  anomaly: ["А сколько это в рублях?", "А за последнюю неделю?"],
  portfolio: ["А при бюджете 80 000 ₽?", "А на 18 месяцев?"],
  staffing: ["А если поступает 18 заявок в день?"],
} as const;

type Source = Evidence["source"];
type Reference = { number: number; source: Source; facts: Evidence[] };
function references(facts: Evidence[]) {
  const groups = new Map<string, Reference>();
  const byFact = new Map<string, Reference>();
  for (const fact of facts) {
    const key = JSON.stringify(fact.source);
    let reference = groups.get(key);
    if (!reference) {
      reference = { number: groups.size + 1, source: fact.source, facts: [] };
      groups.set(key, reference);
    }
    reference.facts.push(fact);
    byFact.set(fact.evidence_id, reference);
  }
  return { rows: [...groups.values()], byFact };
}

function Calculations({ facts, byFact, version, onSource }: {
  facts: Evidence[]; byFact: Map<string, Reference>; version: string; onSource: () => void;
}) {
  if (!facts.length) return <p className="copilot-muted">Для этого ответа расчёты недоступны.</p>;
  return <section className="copilot-section">
    <div className="table-wrap copilot-calculation">
      <table>
        <thead><tr><th scope="col">Показатель</th><th scope="col">Значение</th><th scope="col">Источник</th></tr></thead>
        <tbody>{facts.map((fact) => {
          const reference = byFact.get(fact.evidence_id);
          return <tr key={fact.evidence_id}>
            <th scope="row">{fact.label}{fact.office_id && <small>{fact.office_id}</small>}</th>
            <td>{showValue(fact.value, fact.unit)}</td>
            <td>{reference && <button type="button" className="copilot-citation" onClick={onSource}
              aria-label={`Источники · ${reference.source.label}`}>[{reference.number}]</button>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <p className="copilot-muted">Версия расчёта ответа {version}. Методики и исходные записи доступны по ссылкам в источниках.</p>
  </section>;
}

function Sources({ rows, brief }: { rows: Reference[]; brief?: boolean }) {
  if (!rows.length) return <p className="copilot-muted">Для этого ответа источники недоступны.</p>;
  return <ul className={brief ? "copilot-source-cards" : "copilot-source-list"}>
    {rows.map(({ source, number, facts }) => {
      const labels = [...new Set(facts.flatMap((fact) => fact.office_id ?? []))];
      return <li key={number}>
        <a href={source.href}><strong>{number} · {source.label}</strong></a>
        {showPeriod(source.period) && <small>{showPeriod(source.period)}</small>}
        {!brief && <>
          {[source.dataset_id, source.version, labels.join(", ")].filter(Boolean).length > 0 &&
            <small>{[source.dataset_id, source.version, labels.join(", ")].filter(Boolean).join(" · ")}</small>}
          <p>{facts.map((fact) => fact.label).join(" · ")}</p>
        </>}
      </li>;
    })}
  </ul>;
}

export function CopilotAnswer({ entry, offices, onFollowUp, renderAction }: {
  entry: Exchange; offices: Office[]; onFollowUp: (question: string) => void;
  renderAction: (recommendation: Recommendation, office: string, index: number) => ReactNode;
}) {
  const [view, setView] = useState<View>("answer");
  const [copied, setCopied] = useState("");
  const tabButtons = useRef<Partial<Record<View, HTMLButtonElement>>>({});
  const { answer, question } = entry;
  const { rows: sources, byFact } = references(answer.facts);
  const highlighted = answer.highlights.flatMap((id) => answer.facts.find((fact) => fact.evidence_id === id) ?? []);
  const scope = answer.context?.parameters;
  const officeId = scope?.office_id;
  const office = offices.find(({ id }) => id === officeId)?.name ?? officeId;
  const resource = scope?.resource;
  const context = [
    office,
    typeof resource === "string" ? resources[resource as keyof typeof resources] : undefined,
    scope && showPeriod(scope),
  ].filter(Boolean).join(" · ");
  const related = answer.context && Object.hasOwn(followUps, answer.context.topic)
    ? followUps[answer.context.topic as keyof typeof followUps] : [];
  const id = `reply-${entry.id}`;
  const openSources = () => {
    setView("sources");
    tabButtons.current.sources?.focus();
  };

  function citations(...facts: string[]) {
    const results = [...new Set(facts.flatMap((fact) => byFact.get(fact) ?? []))];
    return results.map(({ number, source }) =>
      <button key={number} type="button" className="copilot-citation" onClick={openSources}
        aria-label={`Источник ${number} · ${source.label}`}>[{number}]</button>);
  }

  function moveTab(event: KeyboardEvent) {
    const offsets: Partial<Record<string, number>> = { ArrowRight: 1, ArrowLeft: -1 };
    const offset = offsets[event.key];
    const next = event.key === "Home" ? tabs[0] : event.key === "End" ? tabs[tabs.length - 1]
      : offset == null ? undefined : tabs[(tabs.indexOf(view) + offset + tabs.length) % tabs.length];
    if (!next) return;
    event.preventDefault();
    setView(next);
    tabButtons.current[next]?.focus();
  }

  async function copyAnswer() {
    const lines = [question, answer.summary,
      ...highlighted.map((fact) => `${fact.label} — ${showValue(fact.value, fact.unit)}`),
      ...answer.hypotheses.map((item) => item.text),
      ...answer.recommendations.map((item) => item.action),
      ...sources.map(({ source }) => new URL(source.href, location.origin).href)];
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopied("Ответ скопирован.");
    } catch {
      setCopied("Не удалось скопировать. Выделите и скопируйте текст вручную.");
    }
  }

  return <article className="copilot-answer" aria-labelledby={`${id}-title`}>
    <header className="copilot-answer-heading">
      <h1 id={`${id}-title`} tabIndex={-1}>{question}</h1>
      <p className="copilot-meta">
        <span className="copilot-mode">{answerMode(answer)}</span>
        {answer.topic && <span>{topics[answer.topic]}</span>}
        {context && <span>{context}</span>}
      </p>
      {answer.fallback_reason && <p className="copilot-muted">{fallbackMessage[answer.fallback_reason]}</p>}
    </header>
    {typeof officeId === "string" && officeId && <OfficeMapPreview key={officeId} officeId={officeId} />}
    <div className="copilot-tabs" role="tablist" aria-label="Разделы ответа" onKeyDown={moveTab}>
      {tabs.map((tab) => (
        <button key={tab} type="button" role="tab" id={`${id}-${tab}`} aria-controls={`${id}-panel`}
          aria-selected={view === tab} tabIndex={view === tab ? 0 : -1}
          ref={(node) => { if (node) tabButtons.current[tab] = node; }}
          onClick={() => setView(tab)}>{views[tab]}</button>
      ))}
    </div>
    <div className="copilot-answer-body" id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${view}`} tabIndex={0}>
      {view === "sources" && <Sources rows={sources} />}
      {view === "calculations" && <Calculations facts={answer.facts} byFact={byFact} version={answer.model_version} onSource={openSources} />}
      {view === "answer" && <>
        {sources.length > 0 && <section className="copilot-section">
          <h2 className="copilot-small-heading">Источники</h2>
          <Sources rows={sources.slice(0, 3)} brief />
        </section>}
        <section className="copilot-section">
          <h2>Основной вывод</h2>
          <p>{answer.summary}</p>
          {highlighted.length > 0 && <dl className="copilot-key-facts">
            {highlighted.map((fact) => <div key={fact.evidence_id}>
              <dt>{fact.label} {citations(fact.evidence_id)}</dt>
              <dd>{showValue(fact.value, fact.unit)}</dd>
            </div>)}
          </dl>}
        </section>
        {answer.hypotheses.length > 0 && <section className="copilot-section">
          <h2>Возможные причины</h2>
          <ul>{answer.hypotheses.map((item, index) => <li key={index}>
            <p>{item.text} {citations(...item.support)}</p>
            {item.limitations.length > 0 && <small>{item.limitations.join(" ")}</small>}
            {item.contradictions.length > 0 && <p>Противоречащие данные {citations(...item.contradictions)}</p>}
          </li>)}</ul>
        </section>}
        {answer.recommendations.length > 0 && <section className="copilot-section">
          <h2>Что сделать в первую очередь</h2>
          <ul>{answer.recommendations.map((item, index) => <li key={index}>
            <p>{item.action} {citations(item.calculation_id)}</p>
            {item.constraints.length > 0 && <small>{item.constraints.join(" ")}</small>}
            {renderAction(item, byFact.get(item.calculation_id)?.facts.find((fact) => fact.evidence_id === item.calculation_id)?.office_id ?? String(officeId ?? ""), index)}
          </li>)}</ul>
        </section>}
        {answer.missing_data.length > 0 && <aside className="copilot-limitations">
          <h2>Каких данных не хватает</h2>
          <ul>{answer.missing_data.map((item) => <li key={item}>{item}</li>)}</ul>
        </aside>}
        <div className="copilot-inline-actions">
          <button type="button" className="button button-subtle" onClick={() => void copyAnswer()}>Скопировать ответ</button>
          <span className="copilot-muted" role="status">{copied}</span>
        </div>
        {related.length > 0 && <section className="copilot-section copilot-related">
          <h2>Связанные вопросы</h2>
          {related.map((item) => <button key={item} type="button" onClick={() => onFollowUp(item)}>{item} <span aria-hidden="true">→</span></button>)}
        </section>}
      </>}
    </div>
  </article>;
}
