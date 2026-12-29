let csrf, revision
export const page = document.body.dataset.page
export function redirectLogin() {
  document.querySelectorAll("form").forEach((f) => f.reset())
  document.querySelector("dialog").replaceChildren()
  location.replace("/login")
}

export function useRevision(data) {
  revision = data.revision
  return data
}

export async function api(path, method = "GET", body, confirmation) {
  const headers = {}
  if (method !== "GET") {
    headers["Content-Type"] = "application/json"
    if (csrf) headers["X-CSRF-Token"] = csrf
    if (revision) headers["If-Match"] = `"${revision}"`
    if (confirmation) headers["X-Confirmation"] = confirmation
  }
  const res = await fetch("/api" + path, { method, headers, body: JSON.stringify(body) }).catch(() => {
    throw Error("网络请求失败，请刷新核实状态")
  })
  if (res.status === 401 && path !== "/login") {
    redirectLogin()
    throw Error("请重新登录")
  }
  if (res.ok && path === "/logs/download") return res.blob()
  const data = await res.json()
  if (!res.ok) {
    const refs = data.references?.map(label).join("、")
    throw Error((data.message || "请求失败") + (refs ? " · " + refs : ""))
  }
  if (path === "/session") csrf = data.csrf_token
  return data
}
export const label = (x) => x.name + " #" + x.id
