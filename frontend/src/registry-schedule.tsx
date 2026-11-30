import React from "react";

export type Interval = {start: string; end: string; next_day: boolean};
export type Exception = {date: string; intervals: Interval[]};
const days = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
const blank = (): Interval => ({start: "09:00", end: "18:00", next_day: false});
export const emptyWeek = (): Interval[][] => days.map(() => []);

export function ScheduleEditor({week, exceptions, legacy, change}: {
  week: Interval[][] | null; exceptions: Exception[]; legacy: string;
  change: (week: Interval[][] | null, exceptions: Exception[]) => void;
}) {
  const current = week ?? emptyWeek();
  function setDay(i: number, intervals: Interval[]) {
    change(current.map((v, n) => n === i ? intervals : v), exceptions);
  }
  function editor(intervals: Interval[], set: (value: Interval[]) => void) {
    return <>
      <label><input type="checkbox" checked={intervals.length === 0} onChange={e => set(e.target.checked ? [] : [blank()])} /> Закрыто</label>
      {intervals.map((v, i) => <div key={i}>
        <label>Открытие <input type="time" required value={v.start} onChange={e => set(intervals.map((x, n) => n === i ? {...x, start: e.target.value} : x))} /></label>{" "}
        <label>Закрытие <input type="time" required value={v.end} onChange={e => set(intervals.map((x, n) => n === i ? {...x, end: e.target.value} : x))} /></label>{" "}
        <label><input type="checkbox" checked={v.next_day} onChange={e => set(intervals.map((x, n) => n === i ? {...x, next_day: e.target.checked} : x))} /> Следующий день</label>{" "}
        <button type="button" onClick={() => set(intervals.map((x, n) => n === i ? {start: "00:00", end: "00:00", next_day: true} : x))}>24 часа</button>{" "}
        <button type="button" onClick={() => set(intervals.filter((_, n) => n !== i))}>Удалить интервал</button>
      </div>)}
      <button type="button" onClick={() => set([...intervals, blank()])}>Добавить интервал</button>
    </>;
  }
  return <fieldset><legend>График работы</legend>
    <p>{week === null ? `Исходный график: «${legacy || "не указан"}». Требует уточнения.` : "Перерыв задаётся раздельными интервалами."}</p>
    <label className="field">Шаблон <select defaultValue="custom" onChange={e => {
      if (e.target.value !== "custom") change(days.map((_, i) => i < Number(e.target.value) ? [blank()] : []), exceptions);
    }}><option value="custom">Индивидуально</option><option value="5">Пн–Пт</option><option value="6">Пн–Сб</option><option value="7">Ежедневно</option></select></label>
    {current.map((intervals, i) => <div key={days[i]}><strong>{days[i]} </strong>{editor(intervals, next => setDay(i, next))}</div>)}
    <button type="button" onClick={() => change(current.map((d, i) => i < 5 ? current[0].map(x => ({...x})) : d), exceptions)}>Копировать понедельник на будни</button>{" "}
    <button type="button" onClick={() => change(current.map(() => current[0].map(x => ({...x}))), exceptions)}>Копировать понедельник на все дни</button>
    <h3>Исключения по дате</h3>
    {exceptions.map((ex, i) => <div key={i}><label>Дата <input type="date" required value={ex.date} onChange={e => change(week, exceptions.map((x, n) => n === i ? {...x, date: e.target.value} : x))} /></label>{editor(ex.intervals, intervals => change(week, exceptions.map((x, n) => n === i ? {...x, intervals} : x)))} <button type="button" onClick={() => change(week, exceptions.filter((_, n) => n !== i))}>Удалить исключение</button></div>)}
    <button type="button" onClick={() => change(week, [...exceptions, {date: "", intervals: []}])}>Добавить исключение</button>
  </fieldset>;
}
