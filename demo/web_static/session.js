"use strict";

const roleLabels = {
  employee: "Сотрудник ОПС",
  office_manager: "Руководитель ОПС",
  operations: "Эксплуатация",
  regional_manager: "Региональный менеджер",
  admin: "Администратор",
};

const SVG_NS = "http://www.w3.org/2000/svg";
const NAV_ICONS = {
  overview: "M3 13h6V3H3v10zm0 8h6v-6H3v6zm8 0h10V11H11v10zm0-18v6h10V3H11z",
  map: "M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5a2.5 2.5 0 1 1 0-5 2.5 2.5 0 0 1 0 5z",
  registry: "M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v4h2a2 2 0 0 1 2 2v10H4zm2-2h8V5H6v14zm10 0h2v-8h-2v8zM8 7h4v2H8V7zm0 4h4v2H8v-2zm0 4h4v2H8v-2z",
  operations: "M7 2v2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-2V2h-2v2H9V2H7zm12 8H5v10h14V10zm-9 3h5v2h-5v-2z",
  portfolio: "M3 17l6-6 4 4 7-7v5h2V5h-8v2h5l-6 6-4-4-7.5 7.5L3 17z",
  simulation: "M9 3v6.17L4.4 16.9A2 2 0 0 0 6.12 20h11.76a2 2 0 0 0 1.72-3.1L15 9.17V3h1V1H8v2h1zm2 0h2v6.73l4.2 7.27H6.8L11 9.73V3z",
  navigation: "M12 2L4.5 20.29l.71.71L12 18l6.79 3 .71-.71L12 2zm0 3.84L16.32 16.3 12 14.38 7.68 16.3 12 5.84z",
};

const NAV_GROUPS = [
  {
    title: "Мониторинг",
    items: [
      { href: "/", label: "Энергообзор", icon: "overview", match: (p) => p === "/" },
      { href: "/infrastructure-map", label: "Карта ОПС", icon: "map", match: (p) => p === "/infrastructure-map" },
      { href: "/anomalies", label: "Суточный перерасход", icon: "overview", match: (p) => p === "/anomalies" },
      { href: "/copilot", label: "ИИ-помощник", icon: "overview", match: (p) => p === "/copilot" },
    ],
  },
  {
    title: "Эксплуатация",
    items: [
      { href: "/registry", label: "Реестр ОПС", icon: "registry", match: (p) => p === "/registry" || p === "/registry/settings" || p === "/office-energy" },
      { href: "/operations", label: "Календарь работ", icon: "operations", match: (p) => p === "/operations" },
      { href: "/incidents", label: "Инциденты", icon: "operations", match: (p) => p === "/incidents" },
      { href: "/automation", label: "Правила", icon: "operations", permission: "automation.manage", match: (p) => p === "/automation" },
    ],
  },
  {
    title: "Аналитика и модели",
    items: [
      { href: "/financial", label: "Финансы сети", icon: "portfolio", permission: "energy.read", match: (p) => p === "/financial" },
      { href: "/savings-portfolio", label: "Портфель экономии", icon: "portfolio", match: (p) => p === "/savings-portfolio" },
      { href: "/simulation", label: "Симуляция", icon: "simulation", match: (p) => p === "/simulation" || p.startsWith("/simulation/") },
      { href: "/navigation", label: "Маршрут бригады", icon: "navigation", match: (p) => p === "/navigation" },
    ],
  },
];

const LAB_ITEMS = [
  { href: "/simulation", label: "Бригады и старение" },
  { href: "/simulation/office", label: "Прогноз по ОПС" },
  { href: "/simulation/modernization", label: "Модернизация" },
  { href: "/simulation/closure", label: "Закрытие ОПС" },
  { href: "/simulation/crisis", label: "Региональная авария" },
  { href: "/simulation/monte-carlo", label: "Монте-Карло" },
  { href: "/simulation/history", label: "История расчётов" },
  { href: "/navigation", label: "Маршрут бригады" },
];

function createNavIcon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "nav-icon");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("fill", "currentColor");
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", NAV_ICONS[name] || NAV_ICONS.overview);
  svg.append(path);
  return svg;
}

function hydrateNavigation() {
  const path = location.pathname.replace(/\/+$/, "") || "/";
  const rail = document.querySelector(".rail");
  if (rail) {
    const nav = rail.querySelector(".rail-nav");
    if (nav) {
      const fragment = document.createDocumentFragment();
      for (const group of NAV_GROUPS) {
        const heading = document.createElement("span");
        heading.className = "rail-group";
        heading.textContent = group.title;
        fragment.append(heading);
        for (const item of group.items) {
          const link = document.createElement("a");
          link.href = item.href;
          if (item.permission) {
            link.dataset.navPermission = item.permission;
            link.hidden = true;
          }
          if (item.match(path)) {
            link.className = "rail-current";
            link.setAttribute("aria-current", "page");
          }
          link.append(createNavIcon(item.icon), document.createTextNode(item.label));
          fragment.append(link);
        }
      }
      nav.replaceChildren(fragment);
    }
    if (!rail.querySelector(".rail-foot")) {
      const foot = document.createElement("div");
      foot.className = "rail-foot";
      const mark = document.createElement("span");
      mark.className = "rail-foot-mark";
      mark.setAttribute("aria-hidden", "true");
      const info = document.createElement("div");
      const strong = document.createElement("strong");
      strong.textContent = "Демонстрационная среда";
      const sub = document.createElement("span");
      sub.textContent = "Post Energy Intelligence";
      info.append(strong, sub);
      foot.append(mark, info);
      rail.append(foot);
    }
  }

  if (path === "/simulation" || path.startsWith("/simulation/") || path === "/navigation") {
    const content = document.querySelector(".content");
    const header = content?.querySelector(".page-header");
    if (content && header) {
      let labNav = content.querySelector(".lab-nav");
      if (!labNav) {
        labNav = document.createElement("nav");
        labNav.className = "lab-nav";
        labNav.setAttribute("aria-label", "Инструменты лаборатории");
        header.after(labNav);
      }
      labNav.replaceChildren(...LAB_ITEMS.map((item) => {
        const link = document.createElement("a");
        link.href = item.href;
        link.textContent = item.label;
        if (item.href === path) {
          link.className = "is-current";
          link.setAttribute("aria-current", "page");
        }
        return link;
      }));
    }
  }
}

if (document.readyState === "complete") {
  hydrateNavigation();
} else {
  document.addEventListener("DOMContentLoaded", hydrateNavigation, {once: true});
}

let currentSession;
window.peiCan = (action) => Boolean(currentSession && (
  !currentSession.enabled || currentSession.permissions.includes(action)
));
window.peiSession = fetch("/api/session").then((response) => response.json()).then((state) => {
  currentSession = state;
  for (const link of document.querySelectorAll("[data-nav-permission]")) {
    link.hidden = !window.peiCan(link.dataset.navPermission);
  }
  if (state.enabled && !state.role) {
    location.replace("/login");
    return;
  }
  if (!state.enabled) return;
  const wrapper = document.createElement("div");
  wrapper.className = "session-controls";
  const label = document.createElement("span");
  label.className = "session-role";
  label.textContent = roleLabels[state.role] || state.role;
  const logout = document.createElement("button");
  logout.type = "button";
  logout.className = "button button-subtle";
  logout.textContent = "Выйти";
  logout.addEventListener("click", async () => {
    logout.disabled = true;
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      if (response.ok) location.replace("/login");
    } finally {
      logout.disabled = false;
    }
  });
  wrapper.append(label, logout);
  const topbar = document.querySelector(".topbar");
  if (topbar) topbar.append(wrapper);
  else if (document.readyState !== "complete") {
    document.addEventListener("DOMContentLoaded", () => document.querySelector(".topbar")?.append(wrapper), {once: true});
  }
}).catch(() => {
  currentSession = { enabled: true, permissions: [] };
});
