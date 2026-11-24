import {$, api, dateLabel, dateValue, html, priceLabel, requestKey, showMessage} from "./common.js";

const data = JSON.parse($("#event-data").textContent);
const endpoint = `/api/events/${encodeURIComponent(data.key)}`;
const filter = $("#service-filter");
const dateBar = $("#date-bar");
const grid = $("#booking-grid");
const bookingDialog = $("#booking-dialog");
const galleryDialog = $("#gallery-dialog");
const bookingForm = $("#booking-form");
const bookingError = $("#booking-error");
const submit = $('button[type="submit"]', bookingForm);
const thumbGroup = $("#gallery-thumbs");
let serviceCode = "all";
let selectedDate;
let selectedSlot;
let draftKey;
let lastSelection = "";
let galleryTeam;
let galleryIndex = 0;

for (const date of document.querySelectorAll("[data-long-date]")) {
  date.textContent = dateLabel(date.dateTime);
}

function renderServices() {
  if (!data.services.some((service) => service.code === serviceCode)) serviceCode = "all";
  filter.innerHTML = data.services.length > 1 ? [
    {code: "all", name: "Все услуги"},
    ...data.services,
  ].map((service) => `
    <button type="button" class="filter-button" data-service="${service.code}"
      aria-pressed="${serviceCode === service.code}">${html(service.name)}</button>`).join("") : "";
  $("#service-lines").innerHTML = data.services.map((service) => `
    <div class="service-line">
      <span><strong>${html(service.name)}</strong><span class="service-duration">${service.duration} мин</span></span>
      ${service.price === null ? "" : `<strong class="price">${html(priceLabel(service.price, data.currency))}</strong>`}
    </div>`).join("") || '<p class="muted">Услуги пока не опубликованы.</p>';
}

function renderDates() {
  const slots = data.slots.filter((slot) => serviceCode === "all" || slot.service === serviceCode);
  const days = [...new Set(slots.map((slot) => slot.date))];
  if (!days.includes(selectedDate)) {
    selectedDate = slots.find((slot) => slot.available)?.date ?? days[0];
  }
  const weekday = new Intl.DateTimeFormat("ru", {weekday: "short", timeZone: "UTC"});
  dateBar.hidden = !days.length;
  dateBar.innerHTML = days.map((day) => {
    const date = dateValue(day);
    const hasSlots = slots.some((slot) => slot.date === day && slot.available);
    return `
      <button class="date-button" type="button" data-date="${day}" aria-pressed="${day === selectedDate}"
        aria-label="${html(dateLabel(day))}${hasSlots ? "" : ", свободных слотов нет"}">
        <span class="date-week">${weekday.format(date)}</span>
        <span class="date-day">${date.getUTCDate()}</span>
        <span class="date-month">${dateLabel(day, {day: undefined, month: "short"})}</span>
      </button>`;
  }).join("");
}

function cardPhotos(team, index) {
  if (!team.portfolio.length) {
    return '<div class="photo-stage photo-empty"><span>Портфолио скоро появится</span></div>';
  }
  const [lead, extra] = team.portfolio;
  return `
    <button type="button" class="photo-stage ${extra ? "with-detail" : ""}" data-gallery="${team.id}"
      aria-label="Портфолио · ${html(team.display_name)}">
      <img class="main-photo" src="${html(lead)}" alt="" ${index > 1 ? 'loading="lazy"' : ""}>
      ${extra ? `<img class="detail-photo" src="${html(extra)}" alt="" loading="lazy">` : ""}
      <span class="portfolio-label">Портфолио <span aria-hidden="true">+</span></span>
    </button>`;
}

function cardSlots(team) {
  const slots = data.slots.filter((slot) =>
    slot.team_id === team.id && slot.date === selectedDate && slot.available
      && (serviceCode === "all" || slot.service === serviceCode));
  if (!slots.length) return '<p class="muted no-slots">Свободных слотов нет</p>';
  return `<div class="time-grid">${slots.map((slot) => {
    const service = data.services.find((item) => item.code === slot.service);
    return `
      <button class="time-button" type="button" data-slot="${slot.id}" ${data.preview ? "disabled" : ""}
        aria-label="${slot.time}, ${html(service.name)}, ${html(team.display_name)}">
        <strong>${slot.time}</strong>
        ${serviceCode === "all" ? `<span>${html(service.name)}</span>` : ""}
      </button>`;
  }).join("")}</div>`;
}

function renderCards() {
  grid.innerHTML = data.teams.map((team, index) => `
    <article class="master-card">
      ${cardPhotos(team, index)}
      <div class="card-body">
        <p class="card-role">${team.members.map((member) => html(member.role)).join(" · ")}</p>
        <h3>${html(team.display_name)}</h3>
        ${cardSlots(team)}
      </div>
    </article>`).join("") || '<p class="empty-card muted">Организатор ещё готовит список мастеров.</p>';
}

function render() {
  renderServices();
  renderDates();
  renderCards();
}

async function refreshSchedule() {
  Object.assign(data, await api(`${endpoint}/schedule`));
  render();
}

function openBooking(slotId) {
  selectedSlot = data.slots.find((slot) => slot.id === slotId);
  if (!selectedSlot || data.preview) return;
  const team = data.teams.find((item) => item.id === selectedSlot.team_id);
  const service = data.services.find((item) => item.code === selectedSlot.service);
  const price = service.price === null ? "" : ` · ${priceLabel(service.price, data.currency)}`;
  $("#booking-summary").textContent =
    `${team.display_name}\n${service.name} · ${selectedSlot.duration} мин${price}\n${dateLabel(selectedSlot.date)}, ${selectedSlot.time}`;
  $("#booking-step").hidden = false;
  $("#success-step").hidden = true;
  bookingDialog.setAttribute("aria-labelledby", "booking-title");
  bookingForm.reset();
  showMessage(bookingError);
  submit.disabled = false;
  draftKey = requestKey();
  lastSelection = "";
  bookingDialog.showModal();
  // The user can review the booking first, without the mobile keyboard opening immediately.
  $("[data-close]", bookingDialog).focus();
}

bookingForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  const fields = Object.fromEntries(new FormData(bookingForm));
  const first = fields.first_name.trim();
  const last = fields.last_name.trim();
  if (!first || !last) {
    showMessage(bookingError, "Введите имя и фамилию.");
    return;
  }
  const newSelection = JSON.stringify([first, last]);
  if (lastSelection && newSelection !== lastSelection) draftKey = requestKey();
  lastSelection = newSelection;
  submit.disabled = true;
  submit.textContent = "Подтверждаем…";
  showMessage(bookingError);
  try {
    const result = await api(`${endpoint}/bookings`, {method: "POST", data: {
      slot_id: selectedSlot.id, slot_version: selectedSlot.version,
      first_name: first, last_name: last, request_key: draftKey,
    }});
    selectedSlot.available = false;
    $("#success-summary").textContent =
      `${result.first_name} ${result.last_name}\n${result.service} · ${result.team}\n${dateLabel(result.date)}, ${result.time}`;
    $("#booking-step").hidden = true;
    $("#success-step").hidden = false;
    bookingDialog.setAttribute("aria-labelledby", "success-title");
    $("#success-title").focus();
    renderDates();
    renderCards();
  } catch (error) {
    showMessage(bookingError, error.message);
    if (error.status === 409 || error.status === 404) {
      refreshSchedule().catch(() => {});
      return;
    }
    submit.disabled = false;
  } finally {
    submit.textContent = "Подтвердить запись";
  }
});

function selectPhoto(index) {
  galleryIndex = (index + galleryTeam.portfolio.length) % galleryTeam.portfolio.length;
  const image = $("#gallery-image");
  image.src = galleryTeam.portfolio[galleryIndex];
  image.alt = `Работа ${galleryIndex + 1} · ${galleryTeam.display_name}`;
  for (const button of thumbGroup.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", Number(button.dataset.photo) === galleryIndex);
  }
}

function openGallery(teamId) {
  galleryTeam = data.teams.find((team) => team.id === teamId);
  if (!galleryTeam?.portfolio.length) return;
  $("#gallery-title").textContent = galleryTeam.display_name;
  thumbGroup.innerHTML = galleryTeam.portfolio.map((photo, index) => `
    <button type="button" data-photo="${index}" aria-label="Работа ${index + 1}">
      <img src="${html(photo)}" alt="" loading="lazy">
    </button>`).join("");
  selectPhoto(0);
  galleryDialog.showModal();
}

filter.addEventListener("click", (event) => {
  const button = event.target.closest("[data-service]");
  if (!button) return;
  serviceCode = button.dataset.service;
  render();
  $(`[data-service="${serviceCode}"]`, filter)?.focus();
});

dateBar.addEventListener("click", (event) => {
  const button = event.target.closest("[data-date]");
  if (!button) return;
  selectedDate = button.dataset.date;
  renderDates();
  renderCards();
  $(`[data-date="${selectedDate}"]`, dateBar)?.focus();
});

grid.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (button?.dataset.slot) openBooking(Number(button.dataset.slot));
  if (button?.dataset.gallery) openGallery(Number(button.dataset.gallery));
});

thumbGroup.addEventListener("click", (event) => {
  const button = event.target.closest("[data-photo]");
  if (button) selectPhoto(Number(button.dataset.photo));
});

galleryDialog.addEventListener("keydown", (event) => {
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    selectPhoto(galleryIndex + (event.key === "ArrowRight" ? 1 : -1));
  }
});

for (const dialog of [bookingDialog, galleryDialog]) {
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog || event.target.closest("[data-close]")) {
      if (dialog === bookingDialog && submit.textContent === "Подтверждаем…") return;
      dialog.close();
    }
  });
}

bookingDialog.addEventListener("cancel", (event) => {
  if (submit.textContent === "Подтверждаем…") event.preventDefault();
});

bookingDialog.addEventListener("close", () => {
  const lastSlot = $(`[data-slot="${selectedSlot?.id}"]`, grid);
  const nextSlot = $("[data-slot]:not(:disabled)", grid);
  const currentDate = $('[aria-pressed="true"]', dateBar);
  (lastSlot || nextSlot || currentDate)?.focus({preventScroll: true});
});

render();
