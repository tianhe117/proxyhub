import {api, notify, run} from "./api.js";
import {refresh} from "./dashboard.js";
import {byId,link as tabLink} from "./ui.js";
import {initSettings} from "./settings.js";

const links = [...document.querySelectorAll("nav a:not(#config)")];
const pages = links.filter(link => link.classList.contains("config-page"));
const config = byId("config");
const tabs = byId("config-tabs");
const mobile = matchMedia("(max-width:950px)");

function layout() {
  config.hidden = !mobile.matches;
  if (mobile.matches) tabs.append(...pages);
  else config.after(...pages);
  showPanels();
}

const reload = byId("refresh");
const logout = byId("logout");
reload.onclick = () => run(reload, refresh);
logout.onclick = () => run(logout, async () => {
  await api("session","DELETE");
  location.replace("/login");
});

const sections = [
  ["dashboard", "overview", "traffic"],
  ["settings", "preferences", "account"]
];

// Mobile tabs use the same headings as desktop cards.
for (const [page, first, second] of sections) {
  const title = id => byId(id).querySelector("h2").textContent.trim();
  byId(page+"-tabs").append(tabLink(title(first),page), tabLink(title(second),second));
}

function showPanels() {
  for (const [page, first, second] of sections) {
    const bar = byId(page+"-tabs");
    const selected = location.hash === "#"+second ? second : page;
    bar.hidden = byId(page).hidden;
    for (const link of bar.children) {
      if (link.hash === "#"+selected) link.setAttribute("aria-current","page");
      else link.removeAttribute("aria-current");
    }
    byId(first).hidden = mobile.matches && selected === second;
    byId(second).hidden = mobile.matches && selected === page;
  }
}

function navigate() {
  notify();
  const parent = sections.find(([, , second]) => location.hash === "#"+second);
  const hash = parent ? "#"+parent[0] : location.hash;
  const active = links.find(link => link.hash === hash) || links[0];
  for (const link of links) {
    document.querySelector(link.hash).hidden = link !== active;
    if (link === active) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  tabs.hidden = !pages.includes(active);
  if (tabs.hidden) config.removeAttribute("aria-current");
  else {
    config.href = active.hash;
    config.setAttribute("aria-current","page");
  }
  showPanels();
  if (location.hash !== "#account") byId("account").reset();
  document.querySelector("h1").textContent = active.textContent;
  document.title = active.textContent + " · ProxyHub";
  reload.hidden = !["#dashboard","#logs"].includes(active.hash);
  logout.hidden = active.hash !== "#settings";
  window.scrollTo(0,0);
  refresh().catch(error => notify(error.message,true));
}

try {
  layout();
  mobile.addEventListener("change",layout);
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
