// Shared helpers: login state, API calls, small UI helpers.

// ---------- login (Amazon Cognito, called directly with fetch) ----------

async function cognito(action, body) {
  const resp = await fetch(`https://cognito-idp.${CONFIG.COGNITO_REGION}.amazonaws.com/`, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-amz-json-1.1",
      "X-Amz-Target": "AWSCognitoIdentityProviderService." + action,
    },
    body: JSON.stringify({ ClientId: CONFIG.COGNITO_CLIENT_ID, ...body }),
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.message || data.__type || "login error");
  return data;
}

async function login(email, password) {
  const data = await cognito("InitiateAuth", {
    AuthFlow: "USER_PASSWORD_AUTH",
    AuthParameters: { USERNAME: email, PASSWORD: password },
  });
  sessionStorage.setItem("idToken", data.AuthenticationResult.IdToken);
}

function register(email, password) {
  return cognito("SignUp", { Username: email, Password: password, UserAttributes: [{ Name: "email", Value: email }] });
}

function confirmRegistration(email, code) {
  return cognito("ConfirmSignUp", { Username: email, ConfirmationCode: code });
}

function logout() {
  sessionStorage.removeItem("idToken");
  location.href = "index.html";
}

// Reads the token payload (only for showing the UI; the backend checks the signature).
function currentUser() {
  const token = sessionStorage.getItem("idToken");
  if (!token) return null;
  const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
  if (payload.exp * 1000 < Date.now()) {
    sessionStorage.removeItem("idToken");
    return null;
  }
  return { email: payload.email, isOrganizer: (payload["cognito:groups"] || []).includes("organizers") };
}

function requireLogin() {
  if (!currentUser()) location.href = "login.html?next=" + encodeURIComponent(location.pathname + location.search);
}

// ---------- API ----------

class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

// Returns {data, headers, ms}. Throws ApiError with the backend's error message.
async function api(method, path, body, extraHeaders = {}) {
  const headers = { ...extraHeaders };
  const token = sessionStorage.getItem("idToken");
  if (token) headers["Authorization"] = "Bearer " + token;
  let payload = body;
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const started = performance.now();
  let resp;
  try {
    resp = await fetch(CONFIG.API_URL + path, { method, headers, body: payload });
  } catch (e) {
    throw new ApiError(0, "NETWORK", "cannot reach the server");
  }
  const ms = Math.round(performance.now() - started);
  const data = resp.status === 204 ? null : await resp.json().catch(() => null);
  if (!resp.ok) {
    if (resp.status === 401 && token) sessionStorage.removeItem("idToken");
    const err = (data && data.error) || { code: "HTTP_" + resp.status, message: (data && data.message) || resp.statusText };
    throw new ApiError(resp.status, err.code, err.message);
  }
  return { data, headers: resp.headers, ms };
}

// ---------- UI helpers ----------

function $(id) {
  return document.getElementById(id);
}

function esc(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}

function showMessage(id, text, ok) {
  $(id).innerHTML = text ? `<div class="${ok ? "ok" : "err"}">${esc(text)}</div>` : "";
}

function errorText(e) {
  return e.status ? `${e.message} (${e.status})` : e.message;
}

function formatDate(iso) {
  return new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function money(value) {
  return Number(value).toFixed(2) + " TRY";
}

function stars(rating) {
  const r = Math.round(Number(rating));
  return "★".repeat(r) + "☆".repeat(5 - r);
}

function param(name) {
  return new URLSearchParams(location.search).get(name);
}

function renderNav() {
  const user = currentUser();
  let links = `<a href="index.html">Search</a>`;
  if (user && user.isOrganizer) links += `<a href="organizer.html">My events</a>`;
  if (user && !user.isOrganizer) links += `<a href="bookings.html">My bookings</a>`;
  links += `<a href="evidence.html">Architecture evidence</a>`;
  links += user
    ? `<span class="who">${esc(user.email)}${user.isOrganizer ? " (organizer)" : ""}</span><a href="#" onclick="logout()">Logout</a>`
    : `<a href="login.html">Login / Register</a>`;
  document.body.insertAdjacentHTML("afterbegin", `<nav><a class="brand" href="index.html">SahneBilet</a>${links}</nav>`);
}
