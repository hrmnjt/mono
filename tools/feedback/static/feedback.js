// The feedback tool's part of a page: a comment on what is in front of you.
// tools/feedback adds this to mono's pages. mono's own script does not know it is here.
//
// A comment says where it was made: the page, the element's tags, ids and classes, the
// window's size, and the keys pressed before it. It never reads what the page says.
(function () {
  "use strict";

  const KEY = "!"; // opens the comment box. mono has no use for this key.
  const KEYS_KEPT = 10; // how many of the keys pressed before a comment go with it
  const QUIET_KEYS = ["Shift", "Control", "Alt", "Meta", "CapsLock"];
  const keys = [];
  let open = false;
  let about = null; // the element the comment is about. None means the whole page.
  let hovered = null;

  function make(tag, className, text) {
    const made = document.createElement(tag);
    made.className = className;
    if (text) made.textContent = text;
    return made;
  }

  const root = make("div", "fb");
  const box = make("div", "fb-box");
  const where = make("p", "fb-where");
  const words = make("textarea", "fb-words");
  const how = make(
    "p",
    "fb-how",
    "Click anything on the page to say what this is about. " +
      "Enter saves, Shift+Enter starts a new line, Esc cancels."
  );
  const save = make("button", "fb-button fb-save", "Save");
  const cancel = make("button", "fb-button", "Cancel");
  const bar = make("div", "fb-bar");
  const start = make("button", "fb-button fb-start");
  const count = make("a", "fb-count");
  const said = make("span", "fb-said");

  box.hidden = true;
  words.rows = 3;
  words.placeholder = "What did you notice, or expect instead?";
  words.setAttribute("aria-label", "Comment");
  save.type = cancel.type = start.type = "button";
  start.append(make("kbd", "fb-key", KEY), " comment");
  count.href = "/feedback/comments";
  said.setAttribute("role", "status");
  box.append(where, words, how, save, cancel);
  bar.append(said, count, start);
  root.append(box, bar);
  // Beside <body>, not inside it: htmx replaces what the body holds when a list is switched.
  document.documentElement.append(root);

  const ours = (el) => el instanceof Node && root.contains(el);
  const inText = (el) => el instanceof Element && el.matches("input, select, textarea");

  // One step of the way to an element: its tag, then its id, or its classes and one
  // attribute that mono's templates write themselves. A button's value is the name of
  // what it does. The value of a box is what was typed into it, and is never read.
  function step(el) {
    if (el.id) return `${el.localName}#${CSS.escape(el.id)}`;
    let text = el.localName;
    for (const name of el.classList) {
      if (!name.startsWith("fb-") && !name.startsWith("htmx-")) text += `.${CSS.escape(name)}`;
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
    if (about) about.classList.remove("fb-about");
    about = el;
    if (about) about.classList.add("fb-about");
    // The box names it by the end of the way to it. The outline on the page shows it.
    const named = about ? path(about).split(" > ").slice(-2).join(" > ") : "";
    where.textContent = "About ";
    where.append(about ? make("code", "fb-code", named) : "the whole page");
  }

  function hover(el) {
    if (hovered) hovered.classList.remove("fb-hover");
    hovered = el;
    if (hovered) hovered.classList.add("fb-hover");
  }

  function openBox() {
    open = true;
    box.hidden = false;
    said.textContent = "";
    document.documentElement.classList.add("fb-commenting");
    point(null);
    words.focus();
  }

  function closeBox() {
    open = false;
    box.hidden = true;
    document.documentElement.classList.remove("fb-commenting");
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
      page: location.pathname + location.search,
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
      answer = await fetch("/feedback/comments", { method: "POST", body: sent });
    } catch {
      answer = null;
    }
    if (!answer || !answer.ok) {
      // The box stays open, with the words still in it.
      said.textContent = "Not saved. Is the feedback tool still running?";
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

  fetch("/feedback/count")
    .then((answer) => answer.json())
    .then((kept) => showCount(kept.count))
    .catch(() => showCount(0));
})();
