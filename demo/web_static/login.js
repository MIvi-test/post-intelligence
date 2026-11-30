"use strict";

const form = document.getElementById("login-form");
const errorMessage = document.getElementById("login-error");
const roleButtons = document.querySelectorAll("[data-demo-user]");

fetch("/api/session").then((response) => response.json()).then((state) => {
  if (state?.demo_users) {
    document.querySelector(".demo-roles").hidden = false;
    form.elements.username.setAttribute("list", "demo-accounts");
  }
}).catch(() => {});

for (const button of roleButtons) {
  button.addEventListener("click", () => {
    form.elements.username.value = button.dataset.demoUser;
    form.elements.password.value = "pei-demo-only";
    for (const item of roleButtons) item.dataset.active = String(item === button);
    errorMessage.hidden = true;
    form.querySelector('button[type="submit"]').focus();
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  errorMessage.hidden = true;
  try {
    const response = await fetch("/api/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.fromEntries(new FormData(form))),
    });
    if (!response.ok) throw new Error((await response.json()).error);
    const passport = new URLSearchParams(location.search).get("passport");
    location.replace(passport ? "/passport?" + new URLSearchParams({ office_id: passport }) : "/");
  } catch (error) {
    errorMessage.textContent = error.message;
    errorMessage.hidden = false;
    form.elements.password.focus();
  } finally {
    button.disabled = false;
  }
});
