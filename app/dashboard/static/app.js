/* Leads dashboard: small progressive enhancements. Every page also works as a plain page without this file. */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  /* account menu (phones) */
  var menu = $("#menu"), menuBtn = $("#menu-btn");
  if (menu && menuBtn) {
    var setMenu = function (open) { menu.classList.toggle("open", open); menuBtn.setAttribute("aria-expanded", String(open)); };
    menuBtn.addEventListener("click", function (e) { e.stopPropagation(); setMenu(!menu.classList.contains("open")); });
    document.addEventListener("click", function (e) { if (!menu.contains(e.target)) setMenu(false); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") setMenu(false); });
  }

  /* search (name, car, showroom, owner; the data-search text never holds a phone number) */
  function applySearch() {
    var input = $("[data-search-input]");
    var q = input ? input.value.trim().toLowerCase() : "";
    var rows = $$("#board .conv"), shown = 0;
    rows.forEach(function (r) {
      var hit = !q || (r.dataset.search || "").indexOf(q) !== -1;
      r.hidden = !hit;
      if (hit) shown++;
    });
    var none = $("#no-match");
    if (none) none.hidden = !(q && rows.length && !shown);
  }
  document.addEventListener("input", function (e) { if (e.target.matches("[data-search-input]")) applySearch(); });
  document.addEventListener("submit", function (e) { if (e.target.querySelector("[data-search-input]")) e.preventDefault(); });

  /* filters apply as soon as they change */
  document.addEventListener("change", function (e) {
    if (!e.target.matches("[data-autosubmit]")) return;
    var form = e.target.form, input = $("[data-search-input]", form);
    if (input) input.disabled = true;  // the search box is client-side only
    form.submit();
  });

  /* follow-up date chips */
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-date]");
    if (!b) return;
    var field = b.closest("form").querySelector("[name=follow_up]");
    if (field) field.value = b.dataset.date;
  });

  /* phones: the "Me" tab opens the account menu */
  var me = $("#menu-btn-2");
  if (me && menu) me.addEventListener("click", function (e) { e.stopPropagation(); menu.classList.toggle("open"); });

  /* open the chat at the newest message */
  var thread = $("#thread");
  if (thread) thread.scrollTop = thread.scrollHeight;
})();
