function api(method, path, body) {
  var opt = { method: method, credentials: 'same-origin', headers: {} };
  if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  return fetch(path, opt).then(function (r) {
    if (r.status === 204) return { ok: true, status: 204, body: null };
    return r.json().then(function (b) { return { ok: r.ok, status: r.status, body: b }; });
  });
}
function esc(s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
function requireLogin() {
  return api('GET', '/api/me').then(function (r) { if (!r.ok) { location.href = '/'; return new Promise(function () {}); } return r.body; });
}
