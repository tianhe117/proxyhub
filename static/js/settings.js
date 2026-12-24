import {api, notify, run} from "./api.js";

const settings = document.getElementById("preferences");
const account = document.getElementById("account");

export async function initSettings() {
  const config = await api("settings");
  account.elements.username.defaultValue = config.username;
  const fields = settings.elements;
  fields.supervisor.value = config.supervisor.interval_s;
  for (const [key,value] of Object.entries(config.health)) {
    if (key === "check_when_idle") fields[key].checked = value;
    else fields[key].value = value;
  }

  settings.onsubmit = event => {
    event.preventDefault();
    run(settings.querySelector("button"), async () => {
      await api("settings","PATCH",{
        supervisor: {interval_s: fields.supervisor.valueAsNumber},
        health: {
          url: fields.url.value,
          interval_s: fields.interval_s.valueAsNumber,
          timeout_s: fields.timeout_s.valueAsNumber,
          expected_status: fields.expected_status.valueAsNumber,
          check_when_idle: fields.check_when_idle.checked
        }
      });
      notify("设置已保存，下次启动内核时生效");
    });
  };
  account.onsubmit = event => {
    event.preventDefault();
    run(account.querySelector("button"), async () => {
      const {username,current_password,new_password,confirm} = Object.fromEntries(new FormData(account));
      if (new_password !== confirm) throw Error("两次输入的新密码不一致");
      if (!new_password && username.trim() === config.username) throw Error("请修改用户名或密码");
      await api("account","PATCH",{username:username.trim(), current_password, new_password:new_password || undefined});
      account.reset();
      location.replace("/login#updated");
    });
  };
}
