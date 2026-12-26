// The comments page: one button that copies every comment, ready to paste.
(function () {
  "use strict";

  const button = document.getElementById("copy");
  const all = document.getElementById("all");
  const copied = document.getElementById("copied");
  if (!button) return;

  button.addEventListener("click", async () => {
    all.select();
    try {
      await navigator.clipboard.writeText(all.value);
      copied.textContent = "Copied.";
    } catch {
      // Some browsers keep the clipboard from a page. The text is selected instead.
      copied.textContent = "Selected. Copy it from the keyboard.";
    }
  });
})();
