document.querySelectorAll("[data-copy]").forEach(button => {
  button.addEventListener("click", async () => {
    const field = document.getElementById(button.dataset.copy);
    const status = document.getElementById("copy-result");
    try {
      await navigator.clipboard.writeText(field.value);
      status.textContent = field.getAttribute("aria-label") + " copied.";
    } catch {
      field.focus();
      field.select();
      status.textContent = "Prompt selected. Use your keyboard to copy.";
    }
  });
});
