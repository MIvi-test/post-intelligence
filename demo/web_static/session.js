"use strict";

function displayCalendarDate(value) {
  return (value ?? "").replace(/^(\d{4})-(\d{2})-(\d{2})(T(?=\d{2}:)|(?=$|\s))/, (_, year, month, day, separator) =>
    `${day}.${month}.${year}${separator ? " " : ""}`,
  );
}

const roleLabels = {
  employee: "Сотрудник ОПС",
  office_manager: "Руководитель ОПС",
  operations: "Эксплуатация",
  regional_manager: "Региональный менеджер",
  admin: "Администратор",
};

const SVG_NS = "http://www.w3.org/2000/svg";
const NAV_ICONS = {
  alert: "M12 3 1 21h22L12 3zm0 4 7.55 12H4.45L12 7zm-1 4h2v4h-2zm0 5h2v2h-2z",
  energy: "m13 2-8 12h5l-1 8 10-12h-6l1-8z",
  chat: "M3 3h18v14H8l-5 4V3zm2 2v12l2-2h12V5H5zm3 3h8v2H8zm0 3h6v2H8z",
  import: "M11 3h2v9l3-3 1.4 1.4L12 16l-5.4-5.6L8 9l3 3V3zM4 16h2v3h12v-3h2v5H4z",
  settings: "M3 5h18v2H3zm0 6h18v2H3zm0 6h18v2H3zM7 3h2v6H7zm8 6h2v6h-2zm-6 6h2v6H9z",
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
    title: "Рабочее пространство",
    items: [
      { href: "/", label: "Главная", icon: "overview", match: (p) => p === "/" },
      { href: "/incidents", label: "Инциденты", icon: "alert", match: (p) => p === "/incidents" || p === "/anomalies" },
      { href: "/registry", label: "Отделения", icon: "registry", match: (p) => (p === "/registry" && !receiptUploadView()) || p === "/passport" },
      { href: "/resources", label: "Потребление и расходы", icon: "energy", match: (p) => p === "/office-energy" || (p === "/resources" && !importView()) },
      { href: "/copilot", label: "ИИ-ассистент", icon: "chat", match: (p) => p === "/copilot" },
    ],
  },
  {
    title: "Эксплуатация",
    items: [
      { href: "/operations", label: "Календарь работ", icon: "operations", match: (p) => p === "/operations" },
      { href: "/infrastructure-map", label: "Карта инфраструктуры", icon: "map", match: (p) => p === "/infrastructure-map" },
      { href: "/navigation", label: "Кризисный навигатор", icon: "navigation", match: (p) => p === "/navigation" },
    ],
  },
  {
    title: "Планирование",
    items: [
      { href: "/financial", label: "Финансы сети", icon: "portfolio", permission: "energy.read", match: (p) => p === "/financial" },
      { href: "/savings-portfolio", label: "Портфель экономии", icon: "portfolio", match: (p) => p === "/savings-portfolio" },
      { href: "/simulation", label: "Симуляции", icon: "simulation", match: (p) => p === "/simulation" || p.startsWith("/simulation/") },
    ],
  },
  {
    title: "Управление",
    items: [
      { href: "/data-import", label: "Данные и импорт", icon: "import", match: (p) => p === "/data-import" || (p === "/registry" && receiptUploadView()) },
      { href: "/resources?view=import#reading-import", label: "Импорт показаний", icon: "import", permission: "energy.import", match: (p) => p === "/resources" && importView() },
      { href: "/geography/import", label: "Импорт географии", icon: "map", permission: "registry.configure", match: (p) => p === "/geography/import" },
      { href: "/registry/settings", label: "Поля и справочники", icon: "settings", permission: "registry.configure", match: (p) => p === "/registry/settings" },
      { href: "/automation", label: "Правила автоматизации", icon: "settings", permission: "automation.manage", match: (p) => p === "/automation" },
    ],
  },
];

function importView() {
  return new URLSearchParams(location.search).get("view") === "import";
}

function receiptUploadView() {
  return new URLSearchParams(location.search).get("view") === "receipt-upload";
}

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

function navigationControls(rail, nav) {
  const root = document.documentElement;
  const mobile = matchMedia("(max-width: 46rem)");
  const tablet = matchMedia("(max-width: 64rem)");
  const toggle = document.createElement("button");
  const menu = document.createElement("button");
  const toggleLabel = document.createElement("span");
  const backdrop = document.createElement("div");
  const tooltip = document.createElement("span");
  const identity = rail.querySelector(".identity");
  const brand = identity?.querySelector("strong");
  if (brand) brand.textContent = "Post Energy Intelligence";
  const subtitle = identity?.querySelector("div:not(.identity-mark) > span");
  if (subtitle) subtitle.textContent = "Управление эффективностью почтовой сети";

  nav.id = "pei-nav";
  toggle.type = menu.type = "button";
  toggle.className = "rail-toggle button button-subtle";
  menu.className = "rail-mobile-toggle button button-subtle";
  toggle.setAttribute("aria-controls", nav.id);
  menu.setAttribute("aria-controls", nav.id);
  menu.textContent = "Меню";
  const markText = document.createElement("span");
  markText.className = "rail-toggle-mark";
  markText.setAttribute("aria-hidden", "true");
  markText.textContent = "☰";
  toggle.append(markText, toggleLabel);
  nav.before(toggle);
  document.querySelector(".topbar")?.prepend(menu);
  backdrop.className = "rail-backdrop";
  backdrop.setAttribute("aria-hidden", "true");
  backdrop.hidden = true;
  rail.before(backdrop);
  tooltip.className = "rail-tooltip";
  tooltip.hidden = true;
  tooltip.setAttribute("aria-hidden", "true");
  document.body.append(tooltip);

  let preference = "";
  try {
    preference = localStorage.getItem("pei-navigation") || "";
  } catch {}
  const compact = () => preference === "compact" || (preference !== "expanded" && tablet.matches);
  const railScrollKey = "pei-navigation-scroll";
  function restoreRailScroll() {
    try {
      rail.scrollTop = Number(sessionStorage.getItem(railScrollKey)) || 0;
    } catch {}
  }
  window.addEventListener("pagehide", () => {
    if (mobile.matches) return;
    try {
      sessionStorage.setItem(railScrollKey, String(rail.scrollTop));
    } catch {}
  });
  window.addEventListener("storage", (event) => {
    if (event.key !== "pei-navigation" && event.key !== null) return;
    preference = event.newValue || "";
    sync();
  });

  const main = document.querySelector("main");
  function setMobileOpen(open) {
    if (main) main.inert = open;
    if (open) {
      rail.setAttribute("role", "dialog");
      rail.setAttribute("aria-modal", "true");
      rail.setAttribute("aria-label", "Меню разделов");
    } else {
      rail.removeAttribute("role");
      rail.removeAttribute("aria-modal");
      rail.removeAttribute("aria-label");
    }
    root.toggleAttribute("data-rail-open", open);
    menu.setAttribute("aria-expanded", String(open));
    backdrop.hidden = !open;
    if (mobile.matches && open) toggle.focus();
  }

  function sync() {
    const collapsed = compact();
    root.dataset.rail = mobile.matches ? "mobile" : collapsed ? "compact" : "expanded";
    const text = mobile.matches ? "Закрыть меню" : collapsed ? "Развернуть меню" : "Свернуть меню";
    toggleLabel.textContent = text;
    toggle.setAttribute("aria-label", text);
    toggle.setAttribute("aria-expanded", String(mobile.matches || !collapsed));
    if (!mobile.matches) setMobileOpen(false);
    tooltip.hidden = true;
  }

  toggle.addEventListener("click", () => {
    if (mobile.matches) {
      setMobileOpen(false);
      menu.focus();
      return;
    }
    preference = compact() ? "expanded" : "compact";
    try {
      localStorage.setItem("pei-navigation", preference);
    } catch {}
    sync();
  });
  menu.addEventListener("click", () => setMobileOpen(true));
  backdrop.addEventListener("click", () => {
    setMobileOpen(false);
    menu.focus();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && root.hasAttribute("data-rail-open")) {
      event.preventDefault();
      setMobileOpen(false);
      menu.focus();
    }
  });
  mobile.addEventListener("change", sync);
  tablet.addEventListener("change", sync);

  for (const link of nav.querySelectorAll("a")) {
    function showTooltip() {
      if (root.dataset.rail !== "compact") return;
      const bounds = link.getBoundingClientRect();
      tooltip.textContent = link.getAttribute("aria-label");
      tooltip.style.left = (bounds.right + 8) + "px";
      tooltip.style.top = (bounds.top + bounds.height / 2) + "px";
      tooltip.hidden = false;
    }
    link.addEventListener("mouseenter", showTooltip);
    link.addEventListener("focus", showTooltip);
    link.addEventListener("mouseleave", () => { tooltip.hidden = true; });
    link.addEventListener("blur", () => { tooltip.hidden = true; });
  }
  rail.addEventListener("scroll", () => { tooltip.hidden = true; });
  sync();
  window.peiSession?.then(() => requestAnimationFrame(restoreRailScroll));
}

function addOfficeSearch() {
  const topbar = document.querySelector(".topbar");
  const themePicker = topbar?.querySelector(".theme-picker");
  if (!themePicker) return;
  const form = document.createElement("form");
  form.className = "topbar-search";
  form.method = "get";
  form.action = "/registry";
  form.setAttribute("role", "search");
  const input = document.createElement("input");
  input.type = "search";
  input.name = "query";
  input.placeholder = "Отделение, код, адрес";
  input.setAttribute("aria-label", "Поиск отделения по коду, названию или адресу");
  input.required = true;
  const submit = document.createElement("button");
  submit.type = "submit";
  submit.className = "button button-subtle";
  submit.textContent = "Найти";
  form.append(input, submit);
  themePicker.before(form);
}

function hydrateNavigation() {
  const path = location.pathname.replace(/\/+$/, "") || "/";
  document.title = document.title.replace(/Почта Энергия|Энергообзор/g, "Post Energy Intelligence");
  // Older screens provide their own main element but no navigation rail.
  if (!document.querySelector(".rail") && ["/automation", "/anomalies", "/passport", "/data-import"].includes(path)) {
    const main = document.querySelector("main");
    if (main) {
      const rail = document.createElement("aside");
      rail.className = "rail";
      rail.innerHTML = '<div class="identity"><div class="identity-mark" aria-hidden="true"></div><div><strong>Post Energy Intelligence</strong><span>Управление эффективностью почтовой сети</span></div></div><nav class="rail-nav" aria-label="Разделы"></nav>';
      main.before(rail);
      main.id ||= "main";
      if (main.classList.contains("content")) {
        main.classList.remove("content", "office-energy-main");
        const content = document.createElement("div");
        content.className = "content";
        const header = main.querySelector(":scope > .topbar");
        for (const child of [...main.childNodes]) if (child !== header) content.append(child);
        main.append(content);
      }
      const header = main.querySelector(":scope > .topbar");
      if (header && path === "/automation") {
        header.querySelectorAll(":scope > a").forEach((link) => link.remove());
        const location = document.createElement("div");
        location.className = "topbar-location";
        location.textContent = "Управление / Правила автоматизации";
        header.prepend(location);
        const theme = document.createElement("label");
        theme.className = "theme-picker";
        theme.textContent = "Тема";
        const picker = document.createElement("select");
        picker.setAttribute("data-theme-picker", "");
        for (const [value, text] of [["system", "Системная"], ["light", "Светлая"], ["dark", "Тёмная"]]) picker.add(new Option(text, value));
        theme.append(picker);
        header.append(theme);
        document.dispatchEvent(new Event("pei:theme-controls"));
      }
    }
  }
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
          const label = document.createElement("span");
          label.className = "nav-label";
          label.textContent = item.label;
          link.setAttribute("aria-label", item.label);
          link.append(createNavIcon(item.icon), label);
          fragment.append(link);
        }
      }
      nav.replaceChildren(fragment);
      navigationControls(rail, nav);
      addOfficeSearch();
      updateNavigationPermissions();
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

let currentSession;
function updateNavigationPermissions() {
  if (currentSession) {
    for (const link of document.querySelectorAll("[data-nav-permission]")) {
      link.hidden = currentSession.enabled && !currentSession.permissions.includes(link.dataset.navPermission);
    }
  }
  for (const group of document.querySelectorAll(".rail-group")) {
    let next = group.nextElementSibling;
    let visible = false;
    while (next?.matches("a")) {
      visible ||= !next.hidden;
      next = next.nextElementSibling;
    }
    group.hidden = !visible;
  }
}

function waitForShell() {
  if (document.querySelector(".rail, main")) { hydrateNavigation(); return; }
  const observer = new MutationObserver(() => {
    if (!document.querySelector(".rail, main")) return;
    observer.disconnect();
    hydrateNavigation();
  });
  observer.observe(document.body, { childList: true, subtree: true });
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", waitForShell, {once: true});
else waitForShell();

window.peiCan = (action) => Boolean(currentSession && (
  !currentSession.enabled || currentSession.permissions.includes(action)
));
window.peiSession = fetch("/api/session").then((response) => response.json()).then((state) => {
  currentSession = state;
  updateNavigationPermissions();
  if (state.enabled && !state.role) {
    location.replace("/login");
    return;
  }
  const wrapper = document.createElement("div");
  wrapper.className = "session-controls";
  const profile = document.createElement("details");
  profile.className = "session-profile";
  const summary = document.createElement("summary");
  summary.className = "button button-subtle";
  summary.textContent = "Профиль";
  const panel = document.createElement("div");
  panel.className = "session-panel";
  const name = document.createElement("strong");
  name.textContent = state.username || "Демонстрационная среда";
  const label = document.createElement("span");
  label.className = "session-role";
  label.textContent = state.role ? (roleLabels[state.role] || state.role) : "Вход не настроен";
  const scope = document.createElement("span");
  scope.textContent = state.scope_office_id ? `Отделение ${state.scope_office_id}`
    : state.scope_region_id ? `Регион ${state.scope_region_id}` : state.enabled ? "Доступ к сети" : "Демонстрационный доступ";
  const theme = document.createElement("label");
  theme.textContent = "Тема ";
  const picker = document.createElement("select");
  picker.setAttribute("data-theme-picker", "");
  for (const [value, text] of [["system", "Системная"], ["light", "Светлая"], ["dark", "Тёмная"]]) picker.add(new Option(text, value));
  theme.append(picker);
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
  panel.append(name, label, scope, theme);
  if (state.enabled) panel.append(logout);
  profile.append(summary, panel);
  wrapper.append(profile);
  function mountProfile() {
    const topbar = document.querySelector(".topbar");
    if (!topbar) return false;
    topbar.append(wrapper);
    document.dispatchEvent(new Event("pei:theme-controls"));
    return true;
  }
  if (!mountProfile()) {
    const observer = new MutationObserver(() => { if (mountProfile()) observer.disconnect(); });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }
  return state;
}).catch(() => {
  currentSession = { enabled: true, permissions: [] };
  return currentSession;
});
