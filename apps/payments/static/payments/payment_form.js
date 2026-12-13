(function () {
  "use strict";

  function init() {
    var unit = document.getElementById("id_unit");
    var amount = document.getElementById("id_amount");
    if (!unit || !amount) {
      return;
    }
    var url = unit.getAttribute("data-unit-due-url");
    var box = document.createElement("div");
    box.className = "help";
    unit.parentNode.appendChild(box);

    function render(data) {
      box.textContent = "Текущо дължимо: " + data.due + " €, аванс: " + data.advance + " € ";
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = "Попълни цялата сума";
      button.addEventListener("click", function () {
        amount.value = data.due;
      });
      box.appendChild(button);
    }

    function load() {
      box.textContent = "";
      if (!unit.value || !url) {
        return;
      }
      fetch(url + "?unit=" + encodeURIComponent(unit.value), { credentials: "same-origin" })
        .then(function (response) {
          return response.ok ? response.json() : null;
        })
        .then(function (data) {
          if (data) {
            render(data);
          }
        });
    }

    unit.addEventListener("change", load);
    load();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
