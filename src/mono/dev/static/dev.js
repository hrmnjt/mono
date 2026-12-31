// The development strip along the bottom of every page served by `mono dev`.
// Shows that the data is invented, the current branch and revision, a link to
// the audit log, and a button to rebuild the invented data.
(function () {
  "use strict";

  function make(tag, className, text) {
    const made = document.createElement(tag);
    made.className = className;
    if (text) made.textContent = text;
    return made;
  }

  const root = make("div", "dev");
  const strip = make("div", "dev-strip");
  const data = make("strong", "dev-data");
  const where = make("span", "dev-where");
  const said = make("span", "dev-said");
  const log = make("a", "dev-link", "Audit log");
  const reset = make("button", "dev-button dev-reset", "Reset");
  said.setAttribute("role", "status");
  log.href = "/log";
  reset.type = "button";
  reset.title = "Build the invented data again.";
  strip.append(data, where, said, log, reset);
  root.append(strip);

  fetch("/dev/about")
    .then((answer) => answer.json())
    .then((about) => {
      data.textContent = "invented data";
      where.textContent = [about.branch, about.revision].filter(Boolean).join(" · ");
      document.documentElement.classList.add("dev-on");
      document.documentElement.append(root);
    })
    .catch(() => {});

  reset.addEventListener("click", async () => {
    const sure = window.confirm("Build the invented data again? What was changed here is lost.");
    if (!sure) return;
    reset.disabled = true;
    said.textContent = "Building the invented data again…";
    let answer = null;
    try {
      answer = await fetch("/dev/reset", { method: "POST" });
    } catch {
      answer = null;
    }
    if (!answer || !answer.ok) {
      reset.disabled = false;
      said.textContent = "Not reset. Is mono dev still running?";
      return;
    }
    if (location.pathname.startsWith("/tasks/")) location.assign("/");
    else location.reload();
  });
})();
