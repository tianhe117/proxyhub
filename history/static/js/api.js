let csrf = "";

export async function api(path, method = "GET", body) {
  const response = await fetch("/api/v1/" + path, {
    method, headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
    body: JSON.stringify(body)
  }).catch(() => { throw Error("无法连接管理服务，请检查网络后重试"); });
  if (response.status === 401 && location.pathname !== "/login") {
    location.replace("/login");
    throw Error("会话已失效");
  }
  if (response.status === 204) return;
  const data = await response.json();
  if (!response.ok) throw Object.assign(Error(data.error?.message || "操作失败"),data.error);
  if (data.csrf_token) csrf = data.csrf_token;
  return data;
}

export function notify(message = "", failed = false) {
  const status = document.querySelector("[role=status]");
  status.textContent = message;
  status.classList.toggle("error", failed);
  if (message) status.scrollIntoView({block:"nearest"});
}

export async function run(button, task) {
  if (button.disabled) return;
  button.disabled = true;
  notify();
  try {
    await task();
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
  }
}
