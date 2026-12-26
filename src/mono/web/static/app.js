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

  // A decision does not wait for the app to answer. Its row goes at once and the
  // focus moves on, so the next key can follow as fast as it is pressed. The write
  // joins a line. The line is sent in order, one request at a time, and when it is
  // empty the page is drawn again from what the app then says.
  const line = []; // writes not yet answered: {url, body, id}
  const gone = new Set(); // tasks whose rows are hidden until the app has answered for them
  const late = []; // keys that leave this page, waiting until it is as the app has it
  let working = false; // the line is being sent
  let stale = false; // the app has had a write since the page was drawn
  const PATIENCE = 20000; // milliseconds to wait for an answer before saying there was none

  const rows = () => Array.from(document.querySelectorAll("[data-row]:not([hidden])"));
  const typing = (el) => el instanceof Element && el.matches("input, select, textarea");
  const here = () => location.pathname + location.search;
  const asking = () => Boolean(document.querySelector(".htmx-request")); // htmx awaits a page

  // Whether something is being filled in: the focus is in a box, or on the button of a
  // form that has one. A page drawn again at that moment would take away what was typed.
  function filling() {
    const at = document.activeElement;
    const form = at && at.closest("form");
    const boxes = "input:not([type=hidden]), select, textarea";
    return typing(at) || Boolean(form && form.querySelector(boxes));
  }

  // Mark the focused row. After an action the row is gone, so the same index
  // is now the next row: the focus moves on by itself.
  function paint() {
    document.querySelectorAll("[data-row]").forEach((row) => {
      if (gone.has(row.dataset.id)) row.hidden = true;
      if (row.hidden) row.classList.remove("focus");
    });
    const all = rows();
    const now = location.pathname;
    if (now !== path) {
      if (editForm.test(now)) {
        // An edit form has no rows. Remember the row it was opened from.
        if (!editForm.test(path)) kept = { path, index, id: focused };
      } else {
        // Another list starts at its top. Coming back from an edit form, the focus
        // returns to the task that was edited, or to its place if it has left the list.
        const back = kept && kept.path === now;
        const at = back ? all.findIndex((row) => row.dataset.id === kept.id) : -1;
        index = at >= 0 ? at : back ? kept.index : 0;
        kept = null;
      }
      path = now;
    }
    index = Math.max(0, Math.min(index, all.length - 1));
    all.forEach((row, i) => row.classList.toggle("focus", i === index));
    if (all[index]) {
      focused = all[index].dataset.id;
      all[index].scrollIntoView({ block: "nearest" });
    }
    // The comb's count is its rows, so it keeps up with the rows that have gone.
    const left = document.getElementById("left");
    if (left) left.textContent = all.length;
    document.documentElement.classList.toggle("sending", working || line.length > 0);
    if (wantsAddBox && focusAddBox()) wantsAddBox = false;
  }

  function click(selector, scope) {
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
    click("[data-cancel]");
  }

  // --- the line ---------------------------------------------------------------------

  // A form that comes back to this same page is a write for the line: every button
  // of a row, undo and redo, the area switch, the clock. It is taken as the form
  // stood when it was sent, so it lands on the task that was shown, whatever the page
  // shows by the time it goes. A row leaves with its decision. If the app keeps the
  // task in this list after all, the row is back when the page is drawn again.
  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      const next = form.elements.namedItem("next");
      if (!next || `/${next.value}` !== location.pathname) return;
      event.preventDefault();
      event.stopPropagation(); // or htmx would send it as well
      const button = event.submitter;
      const body = new URLSearchParams(new FormData(form));
      if (button && button.name) body.append(button.name, button.value);
      const row = form.closest("[data-row]");
      const leaves = row && !(button && button.hasAttribute("data-stays"));
      if (leaves) {
        gone.add(row.dataset.id);
        if (row.contains(document.activeElement)) document.activeElement.blur();
      }
      // The address is read from the attribute: a row's buttons are named "action" too.
      const url = form.getAttribute("action");
      line.push({ url, body, id: leaves ? row.dataset.id : null });
      paint();
      work();
    },
    true,
  );

  // Send what is in the line, and end with the page as the app then has it. Only one
  // request is on its way at any moment, htmx's own included, so the app gets
  // everything in the order it was done.
  async function work() {
    if (working || asking()) return; // when htmx has its page, it calls this again
    working = true;
    try {
      while ((line.length || stale) && !asking()) {
        if (!line.length) {
          if (filling()) break; // the page is drawn when that is over
          stale = false;
          const asked = here();
          const answer = await fetch(asked, { signal: AbortSignal.timeout(PATIENCE) });
          draw(await answer.text(), asked);
          continue;
        }
        // The last write in the line asks for the page in its answer. One with more
        // behind it asks only to hear that it is done.
        const write = line[0];
        const wanted = line.length > 1 ? "return=minimal" : "return=representation";
        stale = false;
        const answer = await fetch(write.url, {
          method: "POST",
          body: write.body,
          headers: { Prefer: wanted },
          keepalive: true, // it still goes if the page is closed just now
          signal: AbortSignal.timeout(PATIENCE),
        });
        const shows = answer.headers.get("Content-Location"); // the page in the answer
        if (answer.status !== 204 && !(answer.ok && shows)) {
          refused(await answer.text());
          break;
        }
        line.shift();
        gone.delete(write.id);
        if (shows && !stale) draw(await answer.text(), shows);
        else stale = true;
      }
    } catch {
      unanswered();
    }
    working = false;
    paint();
    // The page is as the app has it. The keys that waited for that go now, until one
    // of them asks for a page. Once a box is open, the rest were meant as text for it.
    while (late.length && !line.length && !asking()) {
      if (typing(document.activeElement)) late.length = 0;
      else act(late.shift());
    }
  }

  // Put a page the app sent in place of this one, if this is still the page it is.
  // When the page was turned meanwhile, it is the new one that has to be asked for.
  // And a box is never taken away from under what is being typed in it: the page
  // waits until that is over.
  function draw(page, address) {
    if (address !== here() || filling()) {
      stale = true;
      return;
    }
    // htmx would first visit every element of the old page to undo what it had set up
    // there. Nothing it sets up here outlives its element, and on a list of hundreds
    // of rows the visit takes longer than drawing the new page. So the old page goes first.
    document.body.replaceChildren();
    htmx.swap(document.body, page, { swapStyle: "innerHTML" });
  }

  // The app answered, but not that the write was done. Show what it said, as htmx
  // shows any page, and send nothing more.
  function refused(page) {
    line.length = late.length = 0;
    gone.clear();
    stale = false;
    htmx.swap(document.body, page, { swapStyle: "innerHTML" });
  }

  // No answer at all. The rows that were waiting come back, and the page says so.
  function unanswered() {
    document.querySelectorAll("[data-row][hidden]").forEach((row) => {
      if (gone.has(row.dataset.id)) row.hidden = false;
    });
    line.length = late.length = 0;
    gone.clear();
    stale = false;
    const note = document.getElementById("unanswered");
    if (note) note.hidden = false;
    paint();
  }

  // A page that htmx asks for while the line is being sent may cross with a write:
  // either may then lack the other, so the page is asked for again after both.
  document.addEventListener("htmx:beforeRequest", () => {
    if (working) stale = true;
  });
  // When the filling in is over, the page that waited for it is drawn. By the time this
  // runs the focus has settled, so going from one box to the next keeps it waiting.
  document.addEventListener("focusout", () => {
    if (stale) setTimeout(work);
  });
  // When htmx has its answer, or has given up asking, the line goes on.
  document.addEventListener("htmx:afterOnLoad", work);
  document.addEventListener("htmx:sendAbort", work);
  document.addEventListener("htmx:sendError", unanswered);
  document.addEventListener("htmx:timeout", unanswered);
  // Leaving while a decision has not reached the app would lose it: the browser asks first.
  window.addEventListener("beforeunload", (event) => {
    if (line.length) event.preventDefault();
  });

  // --- the keys ---------------------------------------------------------------------

  // What a key does, done now. False when it does nothing here.
  function act(key) {
    const row = rows()[index];
    const control = row && row.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (key === "j") index += 1;
    else if (key === "k") index -= 1;
    else if (key === "u") click("#undo");
    else if (key === "U") click("#redo");
    else if (key === "C") click("#stop");
    else if (key === "a") nextArea();
    else if (key === "?") click("#help summary");
    else if (key === "h") turn(-1);
    else if (key === "l") turn(1);
    else if (key === "n") {
      wantsAddBox = !focusAddBox();
      if (wantsAddBox) click('nav.pages a[href="/today"]');
    } else if (!control) return false;
    else if (control.hasAttribute("data-pick")) pickDay(row);
    else control.click();
    paint();
    return true;
  }

  // Whether a key leaves this page: for another list, for the add box when that is on
  // another page, or by a link in the focused row, such as the one to its edit form.
  function leaves(key) {
    if (key === "n") return !document.getElementById("add");
    const row = rows()[index];
    const control = row && row.querySelector(`[data-key="${CSS.escape(key)}"]`);
    return key === "h" || key === "l" || Boolean(control && control.matches("a"));
  }

  // A key that was pressed. A decision about the focused row is taken at once, and a
  // box on this page opens at once: what is typed next is then text, whatever is still
  // on its way. A key that leaves the page needs the page as the app has it first, so
  // while anything is on its way it waits its turn. From then until the page has turned,
  // only more keys of that kind are taken, to follow it in order. Any other key would be
  // about a page that is going, or about one nobody has seen yet.
  function press(key) {
    if (leaves(key)) {
      if (!working && !line.length && !asking()) return act(key);
      late.push(key);
      return true;
    }
    return !late.length && !asking() && act(key);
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
    // A held key acts once: it would otherwise run down the list by itself.
    if (event.repeat && event.key !== "j" && event.key !== "k") return;
    if (press(event.key)) event.preventDefault();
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
    if (!row) return;
    // The second click of a double click does nothing. A decision takes its row away
    // at once, so that click would land on the row that has just moved up under the
    // pointer, which nobody has read yet.
    if (event.detail > 1) event.preventDefault();
    else if (event.target.closest("[data-pick]")) pickDay(row);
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

  document.addEventListener("DOMContentLoaded", paint);
  document.addEventListener("DOMContentLoaded", tick);
  document.addEventListener("htmx:afterSettle", paint);
  document.addEventListener("htmx:afterSettle", tick);
  window.addEventListener("pageshow", paint);
})();
