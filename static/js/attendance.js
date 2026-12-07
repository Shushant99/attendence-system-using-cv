/* Shared helpers used across Smart Attendance pages. */
(function () {
  'use strict';

  /** Read a cookie (used for the CSRF token in fetch calls). */
  window.getCookie = function (name) {
    const match = document.cookie.split('; ').find((row) => row.startsWith(name + '='));
    return match ? decodeURIComponent(match.split('=')[1]) : null;
  };

  /** Escape text before inserting into innerHTML. */
  window.escapeHtml = function (value) {
    const div = document.createElement('div');
    div.textContent = value == null ? '' : String(value);
    return div.innerHTML;
  };

  /** fetch() wrapper that sends the CSRF token and parses JSON. */
  window.postJSON = async function (url, body) {
    const response = await fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.getCookie('csrftoken') },
      body: JSON.stringify(body || {}),
    });
    let data = null;
    try { data = await response.json(); } catch (e) { /* non-JSON error page */ }
    if (!response.ok) throw new Error((data && data.error) || 'Request failed (' + response.status + ')');
    return data;
  };

  // Dark / light theme toggle (initial theme is set by a tiny script in <head> to avoid a flash).
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.bsTheme = theme;
    const icon = document.querySelector('#theme-toggle i');
    if (icon) icon.className = theme === 'dark' ? 'fas fa-sun' : 'fas fa-moon';
  }

  document.addEventListener('DOMContentLoaded', function () {
    applyTheme(document.documentElement.dataset.theme || 'light');
    const toggle = document.getElementById('theme-toggle');
    if (toggle) toggle.addEventListener('click', function () {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      try { localStorage.setItem('theme', next); } catch (e) { /* private mode */ }
    });

    // Confirm dialogs: <form data-confirm="Are you sure?"> or <button data-confirm="...">
    document.addEventListener('submit', function (event) {
      const form = event.target;
      const message = form.dataset.confirm ||
        (event.submitter && event.submitter.dataset.confirm);
      if (message && !window.confirm(message)) event.preventDefault();
    });

    // Auto-dismiss success/info alerts after a few seconds (warnings & errors stay).
    document.querySelectorAll('.alert-success, .alert-info').forEach(function (alert) {
      setTimeout(function () {
        if (window.bootstrap && document.body.contains(alert)) {
          bootstrap.Alert.getOrCreateInstance(alert).close();
        }
      }, 6000);
    });

    // Disable submit buttons after the first click to avoid double posts (not for AJAX forms).
    document.querySelectorAll('form:not([data-ajax])').forEach(function (form) {
      form.addEventListener('submit', function (event) {
        if (event.defaultPrevented) return;
        form.querySelectorAll('button[type="submit"]:not([data-keep-enabled])').forEach(function (btn) {
          setTimeout(function () { btn.disabled = true; }, 0);
        });
      });
    });

    // Live client-side table filter: <input data-table-filter="#tableId">
    document.querySelectorAll('[data-table-filter]').forEach(function (input) {
      const table = document.querySelector(input.dataset.tableFilter);
      if (!table) return;
      input.addEventListener('input', function () {
        const needle = input.value.trim().toLowerCase();
        table.querySelectorAll('tbody tr').forEach(function (row) {
          row.hidden = needle && !row.textContent.toLowerCase().includes(needle);
        });
      });
    });

    // Image preview for <input type="file" data-preview="#imgId">
    document.querySelectorAll('input[type="file"][data-preview]').forEach(function (input) {
      const img = document.querySelector(input.dataset.preview);
      if (!img) return;
      input.addEventListener('change', function () {
        const file = input.files && input.files[0];
        if (!file) { img.hidden = true; return; }
        img.src = URL.createObjectURL(file);
        img.hidden = false;
      });
    });
  });
})();
