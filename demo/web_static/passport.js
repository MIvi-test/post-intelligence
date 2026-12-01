"use strict";

const el = (id) => document.getElementById(id);
const officeId = new URLSearchParams(location.search).get("office_id");
const statuses = {
  planned: "Запланирована", assigned: "Назначена", accepted: "Принята",
  in_progress: "В работе", rejected: "Требует повторного назначения",
};

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

async function loadPassport() {
  const message = el("passport-message");
  if (!officeId) {
    message.textContent = "Откройте паспорт нужного отделения из реестра.";
    return;
  }
  const query = new URLSearchParams({ office_id: officeId });
  const response = await fetch("/api/office-passport?" + query);
  const data = await response.json();
  if (!response.ok) {
    message.textContent = data.error;
    return;
  }
  const office = data.office;
  el("passport-title").textContent = office.name;
  el("passport-registry").href = "/registry?" + new URLSearchParams({ id: office.id });
  const fields = [
    ["Код ОПС", office.code], ["Адрес", office.address_label], ["График", office.schedule],
    ["Часовой пояс", office.timezone], ["Ответственный", [office.responsible_name, office.responsible_login, office.responsible_role].filter(Boolean).join(" · ")],
  ];
  el("passport-fields").replaceChildren(...fields.flatMap(([title, value]) =>
    [element("dt", title), element("dd", value || "—")]));
  const stamp = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short", timeZone: office.timezone });
  const works = data.works.map((work) => {
    const row = element("li", "");
    const link = element("a", work.title);
    link.href = "/operations?" + new URLSearchParams({
      office_id: office.id, work_id: work.id, planned_day: work.planned_day,
    });
    row.append(link, " · " + statuses[work.status] + " · срок " + stamp.format(new Date(work.due_at)));
    return row;
  });
  el("passport-work-heading").textContent = "Открытые работы (" + data.open_work_count + ")";
  el("passport-works").replaceChildren(...(works.length ? works : [element("li", "Открытых работ нет.")]));
  const image = "/api/office-passport/qr?" + query;
  el("passport-qr").src = image;
  el("passport-download").href = image;
  el("passport-content").hidden = false;
}

loadPassport().catch(() => { el("passport-message").textContent = "Не удалось загрузить паспорт."; });
