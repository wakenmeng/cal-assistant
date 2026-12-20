// Every request goes through here, so all of them carry the same calendar mode.
// Read once per page load: another tab switching modes can't change where this one writes.
export let mode = localStorage.mode === "test" ? "test" : "live";

export const api = (path, opts = {}) =>
  fetch("/api/" + path, { ...opts, headers: { ...opts.headers, ...(mode === "test" && { "X-Cal-Mode": "test" }) } });

export const post = (path, body) =>
  api(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
