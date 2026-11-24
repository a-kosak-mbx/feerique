import {$, api, dateLabel, html, priceLabel, requestKey, showMessage} from "./common.js";

const loginForm = $("#login-form");

if (loginForm) {
  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = $('button[type="submit"]', loginForm);
    submit.disabled = true;
    showMessage($("#login-error"));
    try {
      await api("/api/admin/login", {method: "POST", admin: true, data: {
        password: new FormData(loginForm).get("password"),
      }});
      window.location.reload();
    } catch (error) {
      showMessage($("#login-error"), error.message);
      submit.disabled = false;
    }
  });
}

if ($("#admin-app")) startAdmin();

function startAdmin() {
  const root = $("#admin-app");
  const eventList = $("#event-list");
  const workspace = $("#event-workspace");
  const mastersSection = $("#masters-section");
  const dialog = $("#admin-dialog");
  const form = $("#dialog-form");
  const formError = $("#dialog-error");
  const actions = $("#dialog-actions");
  const fields = $("#dialog-fields");
  const call = async (path, method = "GET", data) => {
    try {
      return await api(`/api/admin${path}`, {method, data, admin: true});
    } catch (error) {
      if (error.status === 401) window.location.reload();
      throw error;
    }
  };
  const serviceDefaults = [
    {code: "full", name: "Полный образ", duration: 90, price: null, enabled: true},
    {code: "makeup", name: "Макияж", duration: 45, price: null, enabled: true},
    {code: "hair", name: "Укладка", duration: 45, price: null, enabled: true},
  ];
  const tabs = [
    ["settings", "Настройки"], ["teams", "Мастера"], ["schedule", "Расписание"], ["bookings", "Записи"],
  ];
  let section = "events";
  let tab = "settings";
  let events = [];
  let masters = [];
  let selected;
  let selectedDay = "";
  let selectedTeam = "";
  let detail;
  let onSave;
  let submitting = false;
  let loading = 0;
  let toastTimer;

  function toast(message, error = false) {
    const element = $("#toast");
    clearTimeout(toastTimer);
    element.classList.toggle("toast-error", error);
    showMessage(element, message);
    toastTimer = setTimeout(() => showMessage(element), error ? 7500 : 3500);
  }

  function button(label, action, id, style = "light") {
    const identifier = id === undefined ? "" : ` data-id="${id}"`;
    return `<button type="button" class="button button-${style}" data-action="${action}"${identifier}>${html(label)}</button>`;
  }

  function renderEvents() {
    eventList.innerHTML = events.map((event) => `
      <button class="event-choice" type="button" data-action="open-event" data-id="${event.id}" aria-pressed="${event.id === selected}">
        <strong>${html(event.title)}</strong>
        <span>${html(dateLabel(event.event_date, {year: "numeric"}))} · ${event.published ? "Открыто" : "Черновик"}</span>
      </button>`).join("") || '<p class="muted">Мероприятий пока нет.</p>';
  }

  function photoEditor(scope, owner) {
    const photos = owner.photos.map((url, index) => `
      <div class="admin-photo">
        <img src="${html(url)}" alt="Работа ${index + 1}" loading="lazy">
        <button type="button" data-action="remove-photo" data-scope="${scope}" data-id="${owner.id}"
          data-url="${html(url)}" aria-label="Удалить фото ${index + 1}">×</button>
      </div>`).join("");
    return `
      <div class="photo-editor">
        ${photos ? `<div class="admin-photos">${photos}</div>` : '<p class="muted">Фото ещё не загружены.</p>'}
        <label class="upload-control button button-light">
          Добавить фото<input type="file" accept="image/jpeg,image/png,image/webp" multiple
            data-upload="${scope}" data-id="${owner.id}">
        </label>
      </div>`;
  }

  function renderMasters() {
    mastersSection.innerHTML = `
      <div class="panel-heading wide-heading">
        <div><h2>База мастеров</h2><p class="muted">Профили и портфолио доступны для новых мероприятий.</p></div>
        ${button("Новый мастер", "new-master", undefined, "dark")}
      </div>
      <div class="people-grid">
        ${masters.map((master) => `
          <article class="admin-panel person">
            <div class="panel-heading"><div><h3>${html(master.name)}</h3><p class="muted">${html(master.role)}</p></div>
              ${button("Изменить", "edit-master", master.id)}
            </div>
            ${photoEditor("master", master)}
          </article>`).join("") || '<p class="muted">Добавьте первого мастера.</p>'}
      </div>`;
  }

  function renderSettings(event, services) {
    const url = `${window.location.origin}/e/${encodeURIComponent(event.public_key)}`;
    return `
      <section class="admin-panel detail-panel">
        <div class="panel-heading"><h3>Параметры мероприятия</h3>${button("Настроить", "edit-event")}</div>
        ${event.description ? `<p class="settings-description muted">${html(event.description)}</p>` : ""}
        <dl class="settings-list">
          <div><dt>Дата</dt><dd>${html(dateLabel(event.event_date, {year: "numeric"}))}</dd></div>
          <div><dt>Локация</dt><dd>${html(event.location || "—")}</dd></div>
          <div><dt>Часовой пояс</dt><dd>${html(event.timezone)}</dd></div>
        </dl>
        <h3 class="settings-subhead">Услуги</h3>
        ${services.map((service) => `
          <div class="service-line">
            <span><strong>${html(service.name)}</strong><span class="service-duration">${service.enabled ? `${service.duration} мин` : "Выключена"}</span></span>
            ${service.price === null ? "" : `<strong class="price">${html(priceLabel(service.price, event.currency))}</strong>`}
          </div>`).join("")}
      </section>
      <section class="admin-panel detail-panel">
        <div class="panel-heading">
          <h3>Ссылка для гостей</h3>
          ${event.published ? '<span class="status status-open">Запись открыта</span>' : '<span class="status">Черновик</span>'}
        </div>
        <label class="link-label">
          ${event.published ? "Отправьте эту ссылку гостям." : "Ссылка заработает после публикации."}
          <input class="guest-url" id="guest-url" readonly value="${html(url)}">
        </label>
        <div class="inline-actions">
          ${button("Копировать ссылку", "copy-link")}
          <a class="button button-light" href="/admin/preview/${event.id}" target="_blank" rel="noopener">Предпросмотр</a>
          ${event.published ? `<a class="button button-light" href="${html(url)}" target="_blank" rel="noopener">Открыть страницу</a>` : ""}
          ${button(event.published ? "Закрыть запись" : "Опубликовать", "toggle-publish", undefined, "dark")}
        </div>
      </section>`;
  }

  function renderTeams(teams) {
    return `
      <div class="panel-heading wide-heading">
        <div><h3>Мастера мероприятия</h3><p class="muted">Для полного образа выберите универсала или добавьте двух мастеров в одну команду.</p></div>
        <div class="inline-actions">
          ${button("Добавить из базы", "new-team", undefined, "dark")}
          ${button("Новый мастер", "new-event-master")}
        </div>
      </div>
      <div class="people-grid">
        ${teams.map((team) => `
          <article class="admin-panel person">
            <div class="panel-heading"><div><h3>${html(team.display_name)}</h3>
              <p class="muted">${team.members.map((master) => html(master.name + " · " + master.role)).join("<br>")}</p></div>
              ${button("Изменить", "edit-team", team.id)}
            </div>
            <h4>Портфолио для мероприятия</h4>
            ${team.photos.length ? "" : '<p class="muted">Гости видят фото из профилей. Загрузите подборку, чтобы заменить их для этого мероприятия.</p>'}
            ${photoEditor("team", team)}
            ${button("Убрать из мероприятия", "remove-team", team.id, "quiet button-danger")}
          </article>`).join("") || '<p class="muted">Добавьте мастеров, чтобы создать расписание.</p>'}
      </div>`;
  }

  function slotFilters(teams, slots) {
    const days = [...new Set(slots.map((slot) => slot.local_start.slice(0, 10)))];
    if (selectedDay && !days.includes(selectedDay)) selectedDay = "";
    if (selectedTeam && !teams.some((team) => String(team.id) === selectedTeam)) selectedTeam = "";
    return `
      <div class="schedule-filters">
        <label>Дата<select id="schedule-day"><option value="">Все даты</option>${days.map((day) =>
          `<option value="${day}" ${selectedDay === day ? "selected" : ""}>${html(dateLabel(day))}</option>`).join("")}</select></label>
        <label>Мастер или команда<select id="schedule-team"><option value="">Все мастера</option>${teams.map((team) =>
          `<option value="${team.id}" ${selectedTeam === String(team.id) ? "selected" : ""}>${html(team.display_name)}</option>`).join("")}</select></label>
      </div>`;
  }

  function bookingActions(slot, bookingsOnly) {
    if (slot.booking_id !== null) {
      return button("Отменить", "cancel-booking", slot.booking_id, "quiet button-danger");
    }
    if (bookingsOnly) return "";
    return `
      ${slot.future && slot.enabled ? button("Записать", "add-guest", slot.id) : ""}
      ${button("Изменить", "edit-slot", slot.id, "quiet")}
      ${button("Удалить", "remove-slot", slot.id, "quiet button-danger")}`;
  }

  function renderSchedule(bookingsOnly) {
    const {event, services, teams, slots: allSlots} = detail;
    const slots = bookingsOnly ? allSlots.filter((slot) => slot.booking_id !== null) : allSlots;
    const filters = slotFilters(teams, slots);
    const visible = slots.filter((slot) => (!selectedDay || slot.local_start.startsWith(selectedDay))
      && (!selectedTeam || String(slot.team_id) === selectedTeam));
    const people = new Map(teams.map((team) => [team.id, team.display_name]));
    const names = new Map(services.map((service) => [service.code, service.name]));
    const canBook = allSlots.some((slot) => slot.future && slot.enabled && slot.booking_id === null);
    return `
      <section class="admin-panel detail-panel">
        <div class="panel-heading wide-heading">
          <div><h3>${bookingsOnly ? "Записи гостей" : "Расписание"}</h3>
            <p class="muted">${bookingsOnly ? `Всего подтверждено: ${slots.length}` : `Местное время · ${html(event.timezone)}`}</p></div>
          <div class="inline-actions">
            ${bookingsOnly ? `
              <a href="/api/admin/events/${event.id}/bookings.xlsx" class="button button-light">Выгрузить Excel</a>
              ${canBook ? button("Записать гостя", "add-guest", undefined, "dark") : ""}
            ` : teams.length ? button("Добавить слот", "new-slot", undefined, "dark") : ""}
          </div>
        </div>
        ${slots.length ? filters : ""}
        ${visible.length ? `
          <div class="schedule-list">
            ${visible.map((slot) => `
              <article class="schedule-row">
                <div class="slot-when"><strong>${slot.local_start.slice(11)}</strong><span>${html(dateLabel(slot.local_start.slice(0, 10)))}</span></div>
                <div class="slot-description"><strong>${html(people.get(slot.team_id))}</strong>
                  <span>${html(names.get(slot.service))} · ${slot.duration} мин${slot.enabled ? "" : " · услуга выключена"}</span>
                </div>
                <span class="${slot.booking_id ? "slot-guest" : "muted"}">${slot.booking_id ? html(`${slot.first_name} ${slot.last_name}`) : slot.future ? "Свободно" : "Прошёл"}</span>
                <div class="inline-actions slot-actions">${bookingActions(slot, bookingsOnly)}</div>
              </article>`).join("")}
          </div>` : `<p class="empty-panel muted">${bookingsOnly ? "Здесь появятся подтверждённые записи." : teams.length ? "Добавьте время для записи или измените фильтр." : "Сначала добавьте мастера в мероприятие."}</p>`}
      </section>`;
  }

  function renderWorkspace() {
    if (!detail) {
      workspace.innerHTML = '<section class="admin-panel detail-panel"><p class="muted">Выберите или создайте мероприятие.</p></section>';
      return;
    }
    const {event, services, teams} = detail;
    const panels = {
      settings: () => renderSettings(event, services),
      teams: () => renderTeams(teams),
      schedule: () => renderSchedule(false),
      bookings: () => renderSchedule(true),
    };
    workspace.innerHTML = `
      <div class="workspace-heading">
        <div><p class="muted">${html(event.location || dateLabel(event.event_date))}${event.is_demo ? " · Демо" : ""}</p>
          <h2>${html(event.title)}</h2></div>
        ${button("Копировать", "copy-event")}
      </div>
      <nav class="workspace-tabs" aria-label="Мероприятие">${tabs.map(([key, label]) =>
        `<button class="filter-button" type="button" data-tab="${key}" aria-pressed="${tab === key}">${label}</button>`).join("")}</nav>
      ${panels[tab]()}`;
  }

  async function refresh({all = false, mastersOnly = false} = {}) {
    const version = ++loading;
    if (mastersOnly) {
      const updated = await call("/masters");
      if (version !== loading) return;
      masters = updated;
      renderMasters();
      return;
    }
    if (all) {
      const [newEvents, newMasters] = await Promise.all([call("/events"), call("/masters")]);
      if (version !== loading) return;
      events = newEvents;
      masters = newMasters;
      selected ??= events[0]?.id;
    }
    const updated = selected ? await call(`/events/${selected}`) : undefined;
    if (version !== loading) return;
    detail = updated;
    renderEvents();
    renderWorkspace();
    if (all) renderMasters();
  }

  function showSection(name) {
    section = name;
    $("#events-section").hidden = section !== "events";
    mastersSection.hidden = section !== "masters";
    for (const button of document.querySelectorAll("[data-section]")) {
      button.setAttribute("aria-pressed", button.dataset.section === section);
    }
  }

  function openDialog(title, markup, save, {label = "Сохранить", extra = false, danger = false} = {}) {
    $("#dialog-heading").textContent = title;
    fields.innerHTML = markup;
    actions.innerHTML = `
      <button class="button button-quiet" type="button" data-dismiss>Отмена</button>
      <button class="button ${danger ? "button-light button-danger" : "button-dark"}" type="submit">${html(label)}</button>
      ${extra ? '<button class="button button-light" type="submit" value="another">Сохранить и добавить ещё</button>' : ""}`;
    showMessage(formError);
    onSave = save;
    if (!dialog.open) dialog.showModal();
  }

  function confirmAction(title, message, save, label) {
    openDialog(title, `<p class="muted">${html(message)}</p>`, save, {label, danger: true});
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submitting) return;
    submitting = true;
    showMessage(formError);
    const key = event.submitter?.value;
    const values = Object.fromEntries(new FormData(form));
    const original = onSave;
    for (const button of actions.querySelectorAll("button")) button.disabled = true;
    try {
      await onSave(values, key);
      if (original === onSave) dialog.close();
    } catch (error) {
      showMessage(formError, error.message);
    } finally {
      submitting = false;
      for (const button of actions.querySelectorAll("button")) button.disabled = false;
    }
  });

  dialog.addEventListener("click", (event) => {
    if (!submitting && (event.target === dialog || event.target.closest("[data-dismiss], #close-dialog"))) dialog.close();
  });
  dialog.addEventListener("cancel", (event) => {
    if (submitting) event.preventDefault();
  });

  function input(label, name, value = "", attributes = "") {
    return `<label>${label}<input name="${name}" value="${html(value)}" ${attributes}></label>`;
  }

  function select(label, name, options, value, required = false) {
    return `<label>${label}<select name="${name}" ${required ? "required" : ""}>${options.map(([key, title]) =>
      `<option value="${html(key)}" ${String(key) === String(value) ? "selected" : ""}>${html(title)}</option>`).join("")}</select></label>`;
  }

  function eventFields(event, services) {
    return `
      ${input("Название", "title", event?.title, 'required maxlength="100"')}
      <div class="form-columns">
        ${input("Дата мероприятия", "event_date", event?.event_date, 'type="date" required')}
        ${input("Локация", "location", event?.location, 'maxlength="160"')}
      </div>
      <label>Описание для гостей<textarea name="description" maxlength="1000" rows="3">${html(event?.description)}</textarea></label>
      <div class="form-columns">
        ${input("Часовой пояс", "timezone", event?.timezone || "Europe/Moscow", 'required maxlength="64"')}
        ${input("Валюта", "currency", event?.currency || "RUB", 'required pattern="[A-Za-z]{3}" maxlength="3"')}
      </div>
      <fieldset class="service-fields">
        <legend>Услуги</legend>
        ${services.map((service) => `<div class="service-setting">
          <label class="check-label"><input type="checkbox" name="enabled-${service.code}" ${service.enabled ? "checked" : ""}>${html(service.name)}</label>
          <div class="form-columns">
            ${input("Минуты", `duration-${service.code}`, service.duration, 'type="number" min="5" max="720" required')}
            ${input("Цена", `price-${service.code}`, service.price, 'type="number" min="0" max="99999999.99" step="0.01" placeholder="—"')}
          </div>
        </div>`).join("")}
      </fieldset>`;
  }

  function eventPayload(values, published) {
    const {title, event_date, location, description, timezone, currency} = values;
    return {
      title, event_date, location, description, timezone, currency: currency.toUpperCase(), published,
      services: serviceDefaults.map(({code}) => ({
        code, duration: Number(values[`duration-${code}`]), price: values[`price-${code}`] || null,
        enabled: Boolean(values[`enabled-${code}`]),
      })),
    };
  }

  function eventForm(edit) {
    const event = edit ? detail.event : undefined;
    const services = edit ? detail.services : serviceDefaults;
    openDialog(edit ? "Настроить мероприятие" : "Новое мероприятие", eventFields(event, services), async (values) => {
      const updated = await call(edit ? `/events/${event.id}` : "/events", edit ? "PUT" : "POST",
        eventPayload(values, event?.published ?? false));
      selected = updated.id;
      tab = "settings";
      await refresh({all: true});
      toast(edit ? "Мероприятие обновлено." : "Черновик создан.");
    }, {label: edit ? "Сохранить" : "Создать черновик"});
  }

  function copyEvent() {
    const event = detail.event;
    openDialog("Копировать мероприятие", `
      <p class="muted">Создадим черновик с теми же мастерами и услугами, а расписание сдвинем на новую дату. Записи гостей в копию не попадут.</p>
      ${input("Название", "title", event.title, 'required maxlength="100"')}
      ${input("Новая дата", "event_date", "", 'type="date" required')}`, async (values) => {
      const copy = await call(`/events/${event.id}/copy`, "POST", values);
      selected = copy.id;
      tab = "settings";
      await refresh({all: true});
      toast("Копия создана.");
    }, {label: "Создать копию"});
  }

  async function togglePublish() {
    const {event, services} = detail;
    const {title, location, description, event_date, timezone, currency} = event;
    await call(`/events/${event.id}`, "PUT", {
      title, location, description, event_date, timezone, currency, published: !event.published,
      services: services.map(({code, price, enabled, duration}) => ({code, price, enabled, duration})),
    });
    await refresh({all: true});
    toast(event.published ? "Запись закрыта." : "Запись открыта по ссылке.");
  }

  function masterForm(master, addToEvent = false) {
    openDialog(master ? "Профиль мастера" : "Новый мастер", `
      ${input("Имя и фамилия", "name", master?.name, 'required maxlength="80"')}
      ${input("Специализация", "role", master?.role, 'required maxlength="80" placeholder="Визажист и стилист"')}
    `, async (values) => {
      const saved = await call(master ? `/masters/${master.id}` : "/masters", master ? "PUT" : "POST", values);
      await refresh({all: true});
      toast("Профиль сохранён.");
      if (addToEvent) teamForm(undefined, saved.id);
    });
  }

  function teamForm(team, newMaster) {
    if (!masters.length) {
      masterForm(undefined, true);
      return;
    }
    const eventId = detail.event.id;
    const options = masters.map((master) => [master.id, `${master.name} · ${master.role}`]);
    openDialog(team ? "Изменить состав" : "Добавить мастеров", `
      ${select("Первый мастер", "first", [["", "Выберите мастера"], ...options], team?.members[0]?.id ?? newMaster, true)}
      ${select("Второй мастер", "second", [["", "Один мастер"], ...options], team?.members[1]?.id ?? "")}
      ${input("Название карточки", "name", team?.name, 'maxlength="160" placeholder="По умолчанию — имена мастеров"')}
    `, async ({first, second, name}) => {
      await call(team ? `/teams/${team.id}` : `/events/${eventId}/teams`, team ? "PUT" : "POST",
        {master_ids: [first, second].filter(Boolean).map(Number), name});
      await refresh();
      toast("Состав сохранён.");
    });
  }

  function slotForm(slot, suggested) {
    const {event, teams, services} = detail;
    const defaults = slot || suggested;
    const service = services.find((item) => item.code === defaults?.service) || services.find((item) => item.enabled) || services[0];
    openDialog(slot ? "Изменить слот" : "Добавить слот", `
      ${select("Мастер или команда", "team_id", teams.map((team) => [team.id, team.display_name]), defaults?.team_id || selectedTeam, true)}
      ${select("Услуга", "service", services.map((item) => [item.code, item.name + (item.enabled ? "" : " · выключена")]), service.code, true)}
      ${input("Дата и время", "local_start", defaults?.local_start || `${selectedDay || event.event_date}T10:00`, 'type="datetime-local" required')}
      ${input("Длительность, минут", "duration", defaults?.duration ?? service.duration, 'type="number" min="5" max="720" required')}
    `, async (values, key) => {
      const payload = {...values, team_id: Number(values.team_id), duration: Number(values.duration)};
      await call(slot ? `/slots/${slot.id}` : `/events/${event.id}/slots`, slot ? "PUT" : "POST", payload);
      await refresh();
      toast("Слот сохранён.");
      if (key === "another") {
        const next = new Date(new Date(`${payload.local_start}Z`).getTime() + payload.duration * 60_000);
        slotForm(undefined, {...payload, local_start: next.toISOString().slice(0, 16)});
      }
    }, {extra: !slot});
    $("select[name=service]", form).addEventListener("change", (event) => {
      const defaults = services.find((item) => item.code === event.target.value);
      $("input[name=duration]", form).value = defaults.duration;
    });
  }

  function guestForm(slot) {
    const {teams, services, slots, event} = detail;
    const available = slots.filter((item) => item.future && item.enabled && item.booking_id === null);
    const options = available.map((item) => {
      const team = teams.find((team) => team.id === item.team_id).display_name;
      const service = services.find((service) => service.code === item.service).name;
      return [item.id, `${dateLabel(item.local_start.slice(0, 10))}, ${item.local_start.slice(11)} · ${team} · ${service}`];
    });
    let key = requestKey();
    let prior = "";
    openDialog("Записать гостя", `
      ${select("Слот", "slot_id", options, slot?.id, true)}
      ${input("Имя", "first_name", "", 'required maxlength="80"')}
      ${input("Фамилия", "last_name", "", 'required maxlength="80"')}`, async (values) => {
      const current = JSON.stringify(values);
      if (prior && current !== prior) key = requestKey();
      prior = current;
      const chosen = available.find((item) => String(item.id) === values.slot_id);
      await call(`/events/${event.id}/bookings`, "POST", {
        ...values, slot_id: chosen.id, slot_version: chosen.version, request_key: key,
      });
      await refresh();
      toast("Гость записан.");
    }, {label: "Записать"});
  }

  root.addEventListener("change", async (event) => {
    const field = event.target;
    if (field.id === "schedule-day" || field.id === "schedule-team") {
      if (field.id === "schedule-day") selectedDay = field.value;
      else selectedTeam = field.value;
      renderWorkspace();
      $(`#${field.id}`)?.focus();
      return;
    }
    if (!field.dataset.upload || !field.files.length) return;
    const photos = [...field.files];
    field.disabled = true;
    const errors = [];
    for (const photo of photos) {
      const body = new FormData();
      body.set("file", photo);
      try {
        await call(`/photos/${field.dataset.upload}/${field.dataset.id}`, "POST", body);
      } catch (error) {
        errors.push(`${photo.name}: ${error.message}`);
      }
    }
    field.disabled = false;
    field.value = "";
    try {
      await refresh(field.dataset.upload === "master" ? {mastersOnly: true} : {});
      toast(errors.join(" ") || "Фото загружены.", errors.length > 0);
    } catch (error) {
      toast(error.message, true);
    }
  });

  async function action(button) {
    const id = Number(button.dataset.id);
    const selectedSlot = detail?.slots.find((slot) => slot.id === id);
    switch (button.dataset.action) {
      case "open-event":
        if (selected === id) break;
        selected = id;
        tab = "settings";
        selectedDay = "";
        selectedTeam = "";
        await refresh();
        workspace.scrollIntoView({block: "nearest"});
        break;
      case "new-event": eventForm(false); break;
      case "edit-event": eventForm(true); break;
      case "copy-event": copyEvent(); break;
      case "toggle-publish": await togglePublish(); break;
      case "copy-link": {
        const input = $("#guest-url");
        try {
          await navigator.clipboard.writeText(input.value);
          toast("Ссылка скопирована.");
        } catch {
          input.select();
          toast("Ссылка выделена для копирования.");
        }
        break;
      }
      case "new-master": masterForm(); break;
      case "new-event-master": masterForm(undefined, true); break;
      case "edit-master": masterForm(masters.find((master) => master.id === id)); break;
      case "new-team": teamForm(); break;
      case "edit-team": teamForm(detail.teams.find((team) => team.id === id)); break;
      case "new-slot": slotForm(); break;
      case "edit-slot": slotForm(selectedSlot); break;
      case "add-guest": guestForm(selectedSlot); break;
      case "remove-team":
        confirmAction("Убрать команду?", "Карточка и её свободные слоты будут удалены из мероприятия.", async () => {
          await call(`/teams/${id}`, "DELETE");
          await refresh();
          toast("Команда убрана.");
        }, "Убрать");
        break;
      case "remove-slot":
        confirmAction("Удалить слот?", "Гости больше не смогут выбрать это время.", async () => {
          await call(`/slots/${id}`, "DELETE");
          await refresh();
          toast("Слот удалён.");
        }, "Удалить");
        break;
      case "cancel-booking":
        confirmAction("Отменить запись?", "Будущий слот снова станет доступен для бронирования.", async () => {
          await call(`/bookings/${id}`, "DELETE");
          await refresh();
          toast("Запись отменена.");
        }, "Отменить запись");
        break;
      case "remove-photo": {
        const {scope, url} = button.dataset;
        confirmAction("Убрать фото?", "Фотография будет убрана из этой подборки.", async () => {
          await call(`/photos/${scope}/${id}`, "DELETE", {url});
          await refresh(scope === "master" ? {mastersOnly: true} : {});
          toast("Фото убрано.");
        }, "Убрать фото");
        break;
      }
    }
  }

  root.addEventListener("click", async (event) => {
    const control = event.target.closest("button");
    if (!control) return;
    if (control.dataset.section) showSection(control.dataset.section);
    if (control.dataset.tab) {
      tab = control.dataset.tab;
      renderWorkspace();
      $(`[data-tab="${tab}"]`, workspace)?.focus();
    }
    if (control.dataset.action) {
      control.disabled = true;
      try {
        await action(control);
      } catch (error) {
        toast(error.message, true);
      } finally {
        control.disabled = false;
      }
    }
  });

  $("#logout").addEventListener("click", async () => {
    try {
      await call("/logout", "POST");
      window.location.reload();
    } catch (error) {
      toast(error.message, true);
    }
  });

  refresh({all: true}).catch((error) => toast(error.message, true));
}
