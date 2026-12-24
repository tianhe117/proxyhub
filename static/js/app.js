import {api, notify, run} from "./api.js";
import {refresh} from "./dashboard.js";
import {initSettings} from "./settings.js";

const links = [...document.querySelectorAll("nav a")];
const reload = document.getElementById("refresh");
const logout = document.getElementById("logout");
reload.onclick = () => run(reload, refresh);
logout.onclick = () => run(logout, async () => {
  await api("session","DELETE");
  location.replace("/login");
});

function navigate() {
  notify();
  const active = links.find(link => link.hash === location.hash) || links[0];
  for (const link of links) {
    document.querySelector(link.hash).hidden = link !== active;
    if (link === active) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  document.getElementById("account").reset();
  document.querySelector("h1").textContent = active.textContent;
  document.title = active.textContent + " · ProxyHub";
  reload.hidden = active.hash !== "#dashboard";
  logout.hidden = active.hash !== "#account";
  window.scrollTo(0,0);
  refresh().catch(error => notify(error.message,true));
}

try {
  await api("session");
  await initSettings();
  navigate();
  window.addEventListener("hashchange", navigate);
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
  setInterval(() => {
    if (!document.hidden && !reload.hidden) reload.click();
  }, 15000);
} catch (error) {
  notify(error.message,true);
}
