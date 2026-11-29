"use strict";

const roleLabels = {
  employee: "Сотрудник ОПС",
  office_manager: "Руководитель ОПС",
  operations: "Эксплуатация",
  regional_manager: "Региональный менеджер",
  admin: "Администратор",
};

let currentSession;
window.peiCan = (action) => Boolean(currentSession && (
  !currentSession.enabled || currentSession.permissions.includes(action)
));
window.peiSession = fetch("/api/session").then((response) => response.json()).then((state) => {
  currentSession = state;
  if (state.enabled && !state.role) {
    location.replace("/login");
    return;
  }
  if (!state.enabled) return;
  const wrapper = document.createElement("div");
  wrapper.className = "session-controls";
  const label = document.createElement("span");
  label.textContent = roleLabels[state.role] || state.role;
  const logout = document.createElement("button");
  logout.type = "button";
  logout.className = "button button-subtle";
  logout.textContent = "Выйти";
  logout.addEventListener("click", async () => {
    logout.disabled = true;
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: "{}",
      });
      if (response.ok) location.replace("/login");
    } finally {
      logout.disabled = false;
    }
  });
  wrapper.append(label, logout);
  document.querySelector(".topbar").append(wrapper);
}).catch(() => {
  currentSession = { enabled: true, permissions: [] };
});
