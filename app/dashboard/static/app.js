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
    var rows = $$("#board tr.lead"), shown = 0;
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

  /* leads table: select rows, show the bulk bar */
  var bulk = $("[data-bulk]");
  if (bulk) {
    var boxes = function () { return $$("#board input[name=keys]"); };
    var all = $("[data-select-all]");
    var sync = function () {
      var on = boxes().filter(function (b) { return b.checked; }).length;
      bulk.classList.toggle("on", on > 0);
      $("[data-bulk-count]", bulk).textContent = on;
      if (all) { all.checked = on > 0 && on === boxes().length; all.indeterminate = on > 0 && on < boxes().length; }
      boxes().forEach(function (b) { b.closest("tr").classList.toggle("sel", b.checked); });
    };
    var clearBtn = $("[data-bulk-clear]", bulk);
    if (clearBtn) {
      clearBtn.addEventListener("click", function () {
        boxes().forEach(function (b) { b.checked = false; });
        if (all) { all.checked = false; all.indeterminate = false; }
        sync();
      });
    }
    document.addEventListener("change", function (e) {
      if (e.target === all) boxes().forEach(function (b) { b.checked = all.checked; });
      if (e.target === all || e.target.matches("#board input[name=keys]")) sync();
    });
  }

  /* quick actions shortcut (Cmd/Ctrl+K) */
  var sideSearch = $("#side-search-trigger");
  function focusQuickSearch() {
    var target = $("[data-search-input], #wa-search");
    if (target) { target.focus(); target.select && target.select(); return true; }
    if (sideSearch && sideSearch.dataset.leadsUrl) { location.href = sideSearch.dataset.leadsUrl; return true; }
    return false;
  }
  if (sideSearch) sideSearch.addEventListener("click", focusQuickSearch);
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && (e.key === "k" || e.key === "K")) {
      e.preventDefault();
      focusQuickSearch();
    }
  });

  /* the whole table row opens the lead (links, buttons and forms keep their own action) */
  document.addEventListener("click", function (e) {
    var row = e.target.closest("tr.lead");
    if (!row || e.target.closest("a, button, form, input") || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    location.href = row.dataset.href;
  });
})();
