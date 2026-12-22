// mono: the keyboard. One key per action. Each key presses a real control in
// the page, so everything here also works by tabbing to that control.
(function () {
  "use strict";

  document.documentElement.classList.remove("no-js");
  let index = 0; // which row has the focus
  let focused = null; // that row's task
  let path = location.pathname;
  let kept = null; // the list and row an edit form was opened from
  let wantsAddBox = false;
  const editForm = /^\/tasks\/[^/]+\/edit$/;

  const rows = () => Array.from(document.querySelectorAll("[data-row]"));
  const typing = (el) => el instanceof Element && el.matches("input, select, textarea");

  // Mark the focused row. After an action the row is gone, so the same index
  // is now the next row: the focus moves on by itself.
  function paint() {
    const all = rows();
    const here = location.pathname;
    if (here !== path) {
      if (editForm.test(here)) {
        // An edit form has no rows. Remember the row it was opened from.
        if (!editForm.test(path)) kept = { path, index, id: focused };
      } else {
        // Another list starts at its top. Coming back from an edit form, the focus
        // returns to the task that was edited, or to its place if it has left the list.
        const back = kept && kept.path === here;
        const at = back ? all.findIndex((row) => row.dataset.id === kept.id) : -1;
        index = at >= 0 ? at : back ? kept.index : 0;
        kept = null;
      }
      path = here;
    }
    index = Math.max(0, Math.min(index, all.length - 1));
    all.forEach((row, i) => row.classList.toggle("focus", i === index));
    if (all[index]) {
      focused = all[index].dataset.id;
      all[index].scrollIntoView({ block: "nearest" });
    }
    if (wantsAddBox && focusAddBox()) wantsAddBox = false;
  }

  function press(selector, scope) {
    const control = (scope || document).querySelector(selector);
    if (control) control.click();
    return Boolean(control);
  }

  function focusAddBox() {
    const box = document.getElementById("add");
    if (box) box.focus();
    return Boolean(box);
  }

  function pickDay(row) {
    const form = row.querySelector("form.pick");
    form.hidden = false;
    form.querySelector("input[type=date]").focus();
  }

  // h and l: the list before or after this one.
  function turn(by) {
    const links = Array.from(document.querySelectorAll("nav.pages a"));
    const next = links[links.findIndex((a) => a.hasAttribute("aria-current")) + by];
    if (next) next.click();
  }

  // a: all, work, personal, and round again.
  function nextArea() {
    const buttons = Array.from(document.querySelectorAll("form.areas button"));
    const now = buttons.findIndex((b) => b.getAttribute("aria-pressed") === "true");
    if (buttons.length) buttons[(now + 1) % buttons.length].click();
  }

  function escape() {
    document.querySelectorAll("form.pick").forEach((form) => (form.hidden = true));
    if (document.activeElement) document.activeElement.blur();
    press("[data-cancel]");
  }

  document.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "Escape") return escape();
    // The add box is text, area, Enter. Browsers do not send a form from its list of
    // choices, so Enter on the area list sends it here.
    if (event.key === "Enter" && event.target instanceof HTMLSelectElement && event.target.form) {
      event.preventDefault();
      return event.target.form.requestSubmit();
    }
    if (typing(event.target)) return;
    // A held key acts once, and a key pressed while the page waits for an answer is
    // dropped: an action only ever lands on the row that is shown as focused.
    if (event.repeat && event.key !== "j" && event.key !== "k") return;
    if (document.querySelector(".htmx-request")) return;
    const row = rows()[index];
    const control = row && row.querySelector(`[data-key="${CSS.escape(event.key)}"]`);
    if (event.key === "j") index += 1;
    else if (event.key === "k") index -= 1;
    else if (event.key === "u") press("#undo");
    else if (event.key === "U") press("#redo");
    else if (event.key === "C") press("#stop");
    else if (event.key === "h") turn(-1);
    else if (event.key === "l") turn(1);
    else if (event.key === "a") nextArea();
    else if (event.key === "?") press("#help summary");
    else if (event.key === "n") {
      wantsAddBox = !focusAddBox();
      if (wantsAddBox) press('nav.pages a[href="/today"]');
    } else if (control && control.hasAttribute("data-pick")) pickDay(row);
    else if (control) control.click();
    else return;
    event.preventDefault();
    paint();
  });

  // A row that is clicked, or reached with Tab, becomes the focused row.
  function choose(event) {
    const row = event.target instanceof Element && event.target.closest("[data-row]");
    if (row && rows().indexOf(row) !== index) {
      index = rows().indexOf(row);
      paint();
    }
    return row;
  }

  document.addEventListener("focusin", choose);
  document.addEventListener("click", (event) => {
    const row = choose(event);
    if (row && event.target.closest("[data-pick]")) pickDay(row);
  });

  // The clock's elapsed time moves on between page loads. It counts on from what the
  // page was given, so it does not matter what this device's own clock says.
  function tick() {
    const shown = document.getElementById("elapsed");
    if (!shown) return;
    if (!shown.dataset.seen) shown.dataset.seen = Date.now();
    const since = (Date.now() - Number(shown.dataset.seen)) / 1000;
    const minutes = Math.floor((Number(shown.dataset.seconds) + since) / 60);
    const rest = String(minutes % 60).padStart(2, "0");
    shown.textContent = minutes >= 60 ? `${Math.floor(minutes / 60)}h ${rest}m` : `${minutes}m`;
  }
  setInterval(tick, 10000);

  document.addEventListener("htmx:sendError", () => {
    const note = document.getElementById("unanswered");
    if (note) note.hidden = false;
  });
  document.addEventListener("DOMContentLoaded", paint);
  document.addEventListener("DOMContentLoaded", tick);
  document.addEventListener("htmx:afterSettle", paint);
  document.addEventListener("htmx:afterSettle", tick);
  window.addEventListener("pageshow", paint);
})();
