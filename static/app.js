"use strict";

(function () {
  const form = document.getElementById("add-form");
  const input = document.getElementById("new-title");
  const list = document.getElementById("task-list");
  const errorEl = document.getElementById("error");
  const statusEl = document.getElementById("status");

  let tasks = [];

  function showError(message) {
    errorEl.textContent = message;
    errorEl.hidden = false;
  }

  function clearError() {
    errorEl.textContent = "";
    errorEl.hidden = true;
  }

  // Send a request to the API. Resolves with parsed JSON (or null for 204),
  // rejects with an Error whose message is suitable for showing to the user.
  async function api(method, path, body) {
    const options = { method, headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (err) {
      throw new Error("Could not reach the server. Is it running?");
    }
    if (response.status === 204) return null;
    let data = null;
    try {
      data = await response.json();
    } catch (err) {
      data = null;
    }
    if (!response.ok) {
      const detail = data && typeof data.error === "string" ? data.error : response.statusText;
      throw new Error("Request failed (" + response.status + "): " + detail);
    }
    return data;
  }

  function updateStatus() {
    if (tasks.length === 0) {
      statusEl.textContent = "No tasks yet. Add one above.";
      statusEl.hidden = false;
    } else {
      const remaining = tasks.filter(function (t) { return !t.done; }).length;
      statusEl.textContent = remaining + " of " + tasks.length + " remaining";
      statusEl.hidden = false;
    }
  }

  function renderTask(task) {
    const li = document.createElement("li");
    li.className = "task" + (task.done ? " done" : "");
    li.dataset.id = String(task.id);

    const checkboxId = "task-" + task.id;
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.id = checkboxId;
    checkbox.checked = task.done;
    checkbox.addEventListener("change", function () {
      toggleTask(task, checkbox);
    });

    const label = document.createElement("label");
    label.htmlFor = checkboxId;
    label.className = "title";
    label.textContent = task.title;

    const del = document.createElement("button");
    del.type = "button";
    del.className = "delete";
    del.textContent = "Delete";
    del.setAttribute("aria-label", "Delete task: " + task.title);
    del.addEventListener("click", function () {
      deleteTask(task, del);
    });

    li.append(checkbox, label, del);
    return li;
  }

  function render() {
    list.replaceChildren.apply(list, tasks.map(renderTask));
    updateStatus();
  }

  async function loadTasks() {
    try {
      const data = await api("GET", "/api/tasks");
      tasks = Array.isArray(data) ? data : [];
      clearError();
      render();
    } catch (err) {
      statusEl.textContent = "Could not load tasks.";
      showError(err.message);
    }
  }

  async function addTask(title) {
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const task = await api("POST", "/api/tasks", { title: title });
      tasks.push(task);
      clearError();
      input.value = "";
      render();
    } catch (err) {
      showError(err.message);
    } finally {
      button.disabled = false;
      input.focus();
    }
  }

  async function toggleTask(task, checkbox) {
    const wanted = checkbox.checked;
    checkbox.disabled = true;
    try {
      const updated = await api("PATCH", "/api/tasks/" + task.id, { done: wanted });
      const i = tasks.findIndex(function (t) { return t.id === task.id; });
      if (i !== -1) tasks[i] = updated;
      clearError();
      render();
      const again = document.getElementById("task-" + task.id);
      if (again) again.focus();
    } catch (err) {
      checkbox.checked = !wanted;
      checkbox.disabled = false;
      showError(err.message);
    }
  }

  async function deleteTask(task, button) {
    button.disabled = true;
    try {
      await api("DELETE", "/api/tasks/" + task.id);
      const i = tasks.findIndex(function (t) { return t.id === task.id; });
      // Move focus to a sensible neighbour so keyboard users are not dropped.
      const next = tasks[i + 1] || tasks[i - 1];
      if (i !== -1) tasks.splice(i, 1);
      clearError();
      render();
      const target = next ? document.getElementById("task-" + next.id) : input;
      if (target) target.focus();
    } catch (err) {
      button.disabled = false;
      showError(err.message);
    }
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    const title = input.value.trim();
    if (!title) {
      input.value = "";
      input.focus();
      return;
    }
    addTask(title);
  });

  loadTasks();
})();
