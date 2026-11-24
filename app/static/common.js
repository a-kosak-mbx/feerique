export const $ = (selector, root = document) => root.querySelector(selector);

const escapes = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
export const html = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => escapes[character]);
export const dateValue = (value) => new Date(`${value}T12:00:00Z`);
export const dateLabel = (value, parts = {}) => Intl.DateTimeFormat("ru", {
  day: "numeric", month: "long", timeZone: "UTC", ...parts,
}).format(dateValue(value));

export function priceLabel(value, currency) {
  return Intl.NumberFormat("ru", {
    style: "currency", currency, minimumFractionDigits: 0, maximumFractionDigits: 2,
  }).format(value);
}

export function requestKey() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function showMessage(element, message = "") {
  element.textContent = message;
  element.hidden = !message;
}

export async function api(path, {method = "GET", data, admin = false} = {}) {
  const headers = {Accept: "application/json"};
  if (admin) headers["X-Admin-Action"] = "1";
  let body = data;
  if (data !== undefined && !(data instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch(path, {method, headers, body});
  } catch {
    throw new Error("Не удалось связаться с сервером. Проверьте подключение.");
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(result.detail || "Сервер не смог обработать запрос.");
    error.status = response.status;
    throw error;
  }
  return result;
}
