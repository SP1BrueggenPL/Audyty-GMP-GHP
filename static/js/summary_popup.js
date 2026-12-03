/* Okno z propozycją podsumowania inspekcji od AI - do zatwierdzenia i ewentualnej poprawy.
   Użycie: openSummaryPopup({ url, inspectionId, csrf, onApprove: function (good, toFix) {...} }) */
(function () {
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  window.openSummaryPopup = function (opts) {
    var overlay = el("div", "choice-overlay");
    var box = el("div", "choice-box");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.style.maxWidth = "680px";

    var h = el("h3", null, "Podsumowanie inspekcji - propozycja AI");
    var info = el("p", "choice-text", "AI analizuje niezgodności…");

    var lblGood = el("label", null, "🙂 Co było ok");
    var good = el("textarea");
    good.rows = 5;
    good.disabled = true;
    var lblFix = el("label", null, "😐 Co jest do poprawki");
    lblFix.style.marginTop = ".6rem";
    lblFix.style.display = "block";
    var toFix = el("textarea");
    toFix.rows = 5;
    toFix.disabled = true;
    good.style.width = toFix.style.width = "100%";

    var note = el("p", "help-text", "Treść przygotowana z wsparciem AI (na bazie zanonimizowanych niezgodności) - sprawdź ją i popraw przed zatwierdzeniem.");

    var actions = el("div", "choice-actions");
    var approve = el("button", "btn btn-primary", "Zatwierdź");
    approve.type = "button";
    approve.disabled = true;
    var again = el("button", "btn btn-outline", "🔄 Wygeneruj ponownie");
    again.type = "button";
    var cancel = el("button", "btn btn-outline", "Anuluj");
    cancel.type = "button";
    actions.appendChild(approve);
    actions.appendChild(again);
    actions.appendChild(cancel);

    [h, info, lblGood, good, lblFix, toFix, note, actions].forEach(function (n) { box.appendChild(n); });
    overlay.appendChild(box);
    document.body.appendChild(overlay);

    function close() { overlay.remove(); }

    function generate() {
      info.textContent = "AI analizuje niezgodności…";
      good.disabled = toFix.disabled = approve.disabled = again.disabled = true;
      var fd = new FormData();
      fd.append("inspection_id", opts.inspectionId);
      fetch(opts.url, { method: "POST", body: fd, headers: { "X-CSRFToken": opts.csrf }, credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          again.disabled = false;
          if (data.summary_good || data.summary_to_fix) {
            good.value = data.summary_good || "";
            toFix.value = data.summary_to_fix || "";
            good.disabled = toFix.disabled = approve.disabled = false;
            info.textContent = "Sprawdź propozycję, popraw ją w razie potrzeby i zatwierdź.";
          } else if (data.available === false) {
            info.textContent = "Funkcja AI nie jest skonfigurowana (brak danych dostępowych Azure OpenAI).";
          } else {
            info.textContent = data.error || "Nie udało się wygenerować podsumowania.";
          }
        })
        .catch(function () {
          again.disabled = false;
          info.textContent = "Błąd połączenia z usługą AI.";
        });
    }

    approve.addEventListener("click", function () {
      var g = good.value.trim(), f = toFix.value.trim();
      close();
      opts.onApprove(g, f);
    });
    again.addEventListener("click", generate);
    cancel.addEventListener("click", close);
    overlay.addEventListener("click", function (e) { if (e.target === overlay) close(); });
    generate();
  };
})();
