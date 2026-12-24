import { $ } from "./ui.js";

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const toggle = $("#theme-toggle");
  toggle.setAttribute("aria-checked", String(theme === "dark"));
  toggle.title = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue("--bar").trim();
}
applyTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
$("#theme-toggle").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem("theme", theme); } catch { /* The choice lasts until the page reloads. */ }
});
