import {api, notify, run} from "./api.js";

const form = document.querySelector("form");
const toggle = form.querySelector("[type=button]");
toggle.onclick = () => {
  const input = form.elements.password;
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  toggle.textContent = show ? "隐藏" : "显示";
  toggle.ariaLabel = toggle.textContent + "密码";
};
if (location.hash === "#updated") {
  notify("账号已更新，请重新登录");
  history.replaceState(null, "", "/login");
}
form.onsubmit = event => {
  event.preventDefault();
  run(form.querySelector(".primary"), async () => {
    await api("session", "POST", Object.fromEntries(new FormData(form)));
    location.replace("/");
  });
};
