(function () {
  "use strict";
  var d = document, root = d.documentElement;
  root.classList.add("js");

  var toast = d.querySelector(".toast"), timer;
  function say(msg) {
    toast.textContent = msg;
    toast.classList.add("on");
    clearTimeout(timer);
    timer = setTimeout(function () { toast.classList.remove("on"); }, 2000);
  }
  function each(sel, fn) { Array.prototype.forEach.call(d.querySelectorAll(sel), fn); }
  function openAround(el) {
    for (var p = el; p; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true;
  }

  // Filters: the tally chips are the filter. The choice is kept in the address, so it can be shared.
  function show(f) {
    each("[data-filter]", function (c) { c.setAttribute("aria-pressed", String(c.dataset.filter === f)); });
    each("[data-state]", function (el) { el.hidden = f !== "all" && el.dataset.state !== f; });
    each("tbody.grp", function (g) {
      var rows = g.querySelectorAll("tr[data-state]"), empty = rows.length > 0;
      Array.prototype.forEach.call(rows, function (r) { if (!r.hidden) empty = false; });
      g.hidden = empty;
    });
    if (f !== "all") each("details.ev[data-state='" + f + "']", function (x) { x.open = true; });
    try { history.replaceState(null, "", f === "all" ? location.pathname + location.search : "#show=" + f); } catch (e) { /* file: pages may refuse */ }
  }
  each("[data-filter]", function (c) {
    c.addEventListener("click", function () {
      var on = c.getAttribute("aria-pressed") === "true";
      show(on && c.dataset.filter !== "all" ? "all" : c.dataset.filter);
    });
  });
  var m = /^#show=(\w+)$/.exec(location.hash);
  if (m && d.querySelector('[data-filter="' + m[1] + '"]')) show(m[1]);

  // Links into the evidence open what they point at, and clear a filter that hides it.
  d.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (!a || a.hash.length < 2 || a.hash.indexOf("#show=") === 0) return;
    var t = d.getElementById(a.hash.slice(1));
    if (!t) return;
    if (t.closest("[hidden]")) show("all");
    if (t.tagName === "DETAILS") t.open = true;
    openAround(t);
    var pop = a.closest("[popover]");
    if (pop) pop.hidePopover();
  });

  // A dot opens its round next to itself. Without this script the round still opens, centred.
  var last = null;
  each(".dot[popovertarget]", function (b) {
    b.addEventListener("click", function (e) {
      var p = d.getElementById(b.getAttribute("popovertarget"));
      if (!p || !p.showPopover) return;
      e.preventDefault();
      var open = p.matches(":popover-open");
      if (open) p.hidePopover();
      if (open && last === b) { last = null; return; }
      last = b;
      try { p.showPopover({ source: b }); } catch (err) { p.showPopover(); }
      var r = b.getBoundingClientRect(), w = p.offsetWidth, h = p.offsetHeight;
      var x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), root.clientWidth - w - 8);
      var y = r.top - h - 6;
      if (y < 8) y = Math.min(r.bottom + 6, innerHeight - h - 8);
      p.style.left = Math.round(x) + "px";
      p.style.top = Math.round(Math.max(8, y)) + "px";
      b.classList.add("from");
    });
  });
  each(".pop", function (p) {
    p.addEventListener("toggle", function (e) {
      if (e.newState === "closed") each(".dot.from", function (b) { b.classList.remove("from"); });
    });
  });

  // Copy: the clipboard if the page may use it, otherwise select the text to copy by hand.
  each("[data-copy]", function (b) {
    b.addEventListener("click", function () {
      var src = d.getElementById(b.dataset.copy);
      if (!src) return;
      var done = b.dataset.copy === "summary-md" ? "Summary copied" : "Issue text copied";
      function byHand() {
        openAround(src);
        var s = getSelection(), rg = d.createRange();
        rg.selectNodeContents(src);
        s.removeAllRanges();
        s.addRange(rg);
        say("Text selected. Copy it with your keyboard.");
      }
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(src.textContent).then(function () { say(done); }, byHand);
      } else byHand();
    });
  });

  // Download the result as JSON, from the copy embedded in this page.
  each("[data-download]", function (b) {
    b.addEventListener("click", function () {
      var s = d.getElementById(b.dataset.download);
      var url = URL.createObjectURL(new Blob([s.textContent], { type: "application/json" }));
      var a = d.createElement("a");
      a.href = url;
      a.download = b.dataset.name;
      d.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    });
  });

  // Print everything, folded or not.
  var opened = [];
  addEventListener("beforeprint", function () {
    each("details:not([open])", function (x) { x.open = true; opened.push(x); });
  });
  addEventListener("afterprint", function () {
    opened.forEach(function (x) { x.open = false; });
    opened = [];
  });
})();
