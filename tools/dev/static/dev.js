// The development tool's part of a page: a strip along the bottom, and comments.
// tools/dev adds this to mono's pages. mono's own script does not know it is here.
//
// The strip says what the data is and which branch and revision are served, and has a
// link to the audit log. On invented data it also has a button that builds the data
// again, and the comment button. On a copy of real tasks it has neither.
//
// A comment says where it was made: the page, the element's tags, ids and classes, the
// window's size, and the keys pressed before it. It never reads what the page says.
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
  said.setAttribute("role", "status");
  log.href = "/log";
  strip.append(data, where, said, log);
  root.append(strip);

  fetch("/dev/about")
    .then((answer) => answer.json())
    .then((about) => {
      const invented = about.data === "invented";
      data.textContent = invented
        ? "invented data"
        : "a copy of your real tasks, thrown away when this stops";
      where.textContent = [about.branch, about.revision].filter(Boolean).join(" · ");
      if (!invented) root.classList.add("dev-real");
      // Beside <body>, not inside it: htmx replaces what the body holds when a list is
      // switched.
      document.documentElement.classList.add("dev-on");
      document.documentElement.append(root);
      if (invented) comments(about.comments);
    })
    .catch(() => {}); // the server is starting again: the next page has the strip

  // Everything below is for invented data only: the reset, and the comments.
  function comments(kept) {
    const KEY = "!"; // opens the comment box. mono has no use for this key.
    const KEYS_KEPT = 10; // how many of the keys pressed before a comment go with it
    const QUIET_KEYS = ["Shift", "Control", "Alt", "Meta", "CapsLock"];
    const keys = [];
    let open = false;
    let about = null; // the element the comment is about. None means the whole page.
    let hovered = null;

    const box = make("div", "dev-box");
    const aboutLine = make("p", "dev-about-line");
    const words = make("textarea", "dev-words");
    const how = make(
      "p",
      "dev-how",
      "Click anything on the page to say what this is about. " +
        "Enter saves, Shift+Enter starts a new line, Esc cancels."
    );
    const save = make("button", "dev-button dev-save", "Save");
    const cancel = make("button", "dev-button", "Cancel");
    const reset = make("button", "dev-button dev-reset", "Reset");
    const start = make("button", "dev-button dev-start");
    const count = make("a", "dev-count");

    box.hidden = true;
    words.rows = 3;
    words.placeholder = "What did you notice, or expect instead?";
    words.setAttribute("aria-label", "Comment");
    save.type = cancel.type = start.type = reset.type = "button";
    reset.title = "Build the invented data again. Comments are kept.";
    start.append(make("kbd", "dev-key", KEY), " comment");
    count.href = "/dev/comments";
    box.append(aboutLine, words, how, save, cancel);
    strip.append(reset, count, start);
    root.prepend(box);

    const ours = (el) => el instanceof Node && root.contains(el);
    const inText = (el) => el instanceof Element && el.matches("input, select, textarea");

    // One step of the way to an element: its tag, then its id, or its classes and one
    // attribute that mono's templates write themselves. A button's value is the name of
    // what it does. The value of a box is what was typed into it, and is never read.
    function step(el) {
      if (el.id) return `${el.localName}#${CSS.escape(el.id)}`;
      let text = el.localName;
      for (const name of el.classList) {
        if (!name.startsWith("dev-") && !name.startsWith("htmx-")) text += `.${CSS.escape(name)}`;
      }
      const told =
        el.localName === "button" && el.hasAttribute("value")
          ? "value"
          : ["name", "data-key"].find((name) => el.hasAttribute(name));
      if (told) text += `[${told}="${CSS.escape(el.getAttribute(told))}"]`;
      return text;
    }

    // The way from the body down to an element, as a selector that finds it again. A step
    // that fits a neighbour as well says which one of its kind it is.
    function path(el) {
      const steps = [];
      for (let node = el; node && node !== document.body; node = node.parentElement) {
        const beside = Array.from(node.parentElement ? node.parentElement.children : []);
        const own = step(node);
        const shared = beside.some((other) => other !== node && step(other) === own);
        const kind = beside.filter((other) => other.localName === node.localName);
        steps.unshift(shared ? `${own}:nth-of-type(${kind.indexOf(node) + 1})` : own);
        if (node.id) break; // an id is the only one of its kind: the way starts there
      }
      return steps.join(" > ");
    }

    // What a click means: the button, link or label under it, or else the element itself.
    function chosen(el) {
      if (!(el instanceof Element)) return null;
      const picked = el.closest("button, a, summary, label") || el;
      return picked === document.body || picked === document.documentElement ? null : picked;
    }

    function point(el) {
      if (about) about.classList.remove("dev-about");
      about = el;
      if (about) about.classList.add("dev-about");
      // The box names it by the end of the way to it. The outline on the page shows it.
      const named = about ? path(about).split(" > ").slice(-2).join(" > ") : "";
      aboutLine.textContent = "About ";
      aboutLine.append(about ? make("code", "dev-code", named) : "the whole page");
    }

    function hover(el) {
      if (hovered) hovered.classList.remove("dev-hover");
      hovered = el;
      if (hovered) hovered.classList.add("dev-hover");
    }

    function openBox() {
      open = true;
      box.hidden = false;
      said.textContent = "";
      document.documentElement.classList.add("dev-commenting");
      point(null);
      words.focus();
    }

    function closeBox() {
      open = false;
      box.hidden = true;
      document.documentElement.classList.remove("dev-commenting");
      point(null);
      hover(null);
      words.blur();
    }

    function showCount(number) {
      count.textContent = number === 1 ? "1 comment" : `${number} comments`;
    }

    async function send() {
      const text = words.value.trim();
      if (!text) return words.focus();
      const rows = Array.from(document.querySelectorAll("[data-row]"));
      const row = about && about.closest("[data-row]");
      const sent = new URLSearchParams({
        text,
        page: location.pathname, // the path only: what was searched for or picked is not kept
        about: about ? path(about) : "",
        task: (row && row.dataset.id) || "",
        width: window.innerWidth,
        height: window.innerHeight,
        rows: rows.length,
        focus: rows.findIndex((one) => one.classList.contains("focus")) + 1,
        keys: keys.join(" "),
      });
      let answer = null;
      try {
        answer = await fetch("/dev/comments", { method: "POST", body: sent });
      } catch {
        answer = null;
      }
      if (!answer || !answer.ok) {
        // The box stays open, with the words still in it.
        said.textContent = "Not saved. Is mono dev still running?";
        return;
      }
      const kept = await answer.json();
      keys.length = 0;
      words.value = "";
      closeBox();
      showCount(kept.count);
      said.textContent = `Saved comment ${kept.number}.`;
    }

    // These listen on the window, on the way down, so they hear a key or a click before
    // mono's script and htmx do, and can keep it from them.
    window.addEventListener(
      "keydown",
      (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (!open) {
          if (inText(event.target)) return; // typed into one of mono's boxes: not ours to keep
          if (event.key === KEY) {
            event.preventDefault();
            event.stopPropagation();
            openBox();
          } else if (!event.repeat && !QUIET_KEYS.includes(event.key)) {
            keys.push(event.key === " " ? "Space" : event.key);
            if (keys.length > KEYS_KEPT) keys.shift();
          }
          return;
        }
        // While the box is open no key reaches mono: there Esc cancels an edit, and a
        // letter acts on the focused row.
        event.stopPropagation();
        if (event.key === "Escape") {
          event.preventDefault();
          closeBox();
        } else if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
          if (event.target === words) {
            event.preventDefault();
            send();
          }
        }
      },
      true
    );

    // While the box is open, a click on the page points at something and presses nothing.
    window.addEventListener(
      "mousedown",
      (event) => {
        if (!open || ours(event.target)) return;
        event.preventDefault(); // the comment box keeps the focus
        event.stopPropagation();
      },
      true
    );
    window.addEventListener(
      "click",
      (event) => {
        if (!open || ours(event.target)) return;
        event.preventDefault();
        event.stopPropagation();
        point(chosen(event.target));
        words.focus();
      },
      true
    );
    window.addEventListener(
      "mouseover",
      (event) => {
        if (open) hover(ours(event.target) ? null : chosen(event.target));
      },
      true
    );

    start.addEventListener("click", () => (open ? closeBox() : openBox()));
    cancel.addEventListener("click", closeBox);
    save.addEventListener("click", send);

    // Reset: the invented data is built again from nothing. The comments are not part of
    // it, and stay.
    reset.addEventListener("click", async () => {
      const sure = window.confirm(
        "Build the invented data again? What was changed here is lost. Comments are kept."
      );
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
      // A task's own page went with the task: its list is the place to land.
      if (location.pathname.startsWith("/tasks/")) location.assign("/");
      else location.reload();
    });

    showCount(kept);
  }
})();
