/* Small, dependency-free enhancements. The site works without them. */
(() => {
  /* ---------- Light / dark toggle ---------- */
  const root = document.documentElement;
  const toggle = document.getElementById("theme-toggle");
  if (toggle) {
    toggle.addEventListener("click", () => {
      const dark = root.dataset.theme
        ? root.dataset.theme === "dark"
        : matchMedia("(prefers-color-scheme: dark)").matches;
      root.dataset.theme = dark ? "light" : "dark";
      localStorage.setItem("theme", root.dataset.theme);
    });
  }

  /* ---------- Copy buttons (BibTeX, e-mail) ---------- */
  document.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-copy], [data-copy-text]");
    if (!btn) return;
    const text = btn.dataset.copyText ?? btn.parentElement.querySelector("pre").textContent;
    try {
      await navigator.clipboard.writeText(text);
      btn.textContent = "Copied";
    } catch {
      btn.textContent = "Copy failed";
    }
    setTimeout(() => (btn.textContent = "Copy"), 1600);
  });

  /* ---------- Publication library filters ---------- */
  const list = document.getElementById("library-list");
  if (!list) return;
  const $ = (id) => document.getElementById(id);
  const f = { dir: $("f-dir"), kind: $("f-kind"), year: $("f-year"), q: $("f-q"), award: $("f-award") };
  const items = [...list.children];
  const count = $("count"), empty = $("empty"), reset = $("f-reset");

  const params = new URLSearchParams(location.search);
  for (const k of ["dir", "kind", "year", "q"]) if (params.get(k)) f[k].value = params.get(k);
  f.award.checked = params.get("award") === "1";

  const norm = (s) => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");

  const apply = () => {
    const terms = norm(f.q.value).split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const li of items) {
      const d = li.dataset;
      const ok =
        (!f.dir.value || d.dir === f.dir.value) &&
        (!f.kind.value || d.kind === f.kind.value || (f.kind.value === "conference" && d.kind === "workshop")) &&
        (!f.year.value || d.year === f.year.value) &&
        (!f.award.checked || d.award === "1") &&
        terms.every((t) => norm(d.q).includes(t));
      li.hidden = !ok;
      if (ok) shown++;
    }
    count.textContent = shown;
    empty.hidden = shown > 0;
    const u = new URLSearchParams();
    for (const k of ["dir", "kind", "year"]) if (f[k].value) u.set(k, f[k].value);
    if (f.q.value.trim()) u.set("q", f.q.value.trim());
    if (f.award.checked) u.set("award", "1");
    reset.hidden = ![...u.keys()].length;
    history.replaceState(null, "", (u.toString() ? `?${u}` : location.pathname) + location.hash);
  };

  for (const el of Object.values(f)) el.addEventListener(el.tagName === "INPUT" && el.type !== "checkbox" ? "input" : "change", apply);
  reset.addEventListener("click", () => {
    f.dir.value = f.kind.value = f.year.value = f.q.value = "";
    f.award.checked = false;
    apply();
  });
  apply();
})();
