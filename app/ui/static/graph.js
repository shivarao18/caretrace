(function () {
  var nodes = document.querySelectorAll("[data-node]");
  nodes.forEach(function (node) {
    if (!node.hasAttribute("tabindex")) {
      node.tabIndex = 0;
    }
    node.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" && event.key !== " ") {
        return;
      }
      var href = node.getAttribute("href");
      if (!href) {
        return;
      }
      event.preventDefault();
      window.location.assign(href);
    });
  });
})();
