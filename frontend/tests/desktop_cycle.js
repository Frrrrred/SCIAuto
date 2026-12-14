// Loaded only by the isolated WebView2 test executable.
(() => {
  const status = window.__desktopCheck = {cycles: 0, guides: 0, steps: 0, nodes: 0, errors: 0};
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const fail = reason => {
    status.errors++;
    status.failed = true;
    status.reason = String(reason).split("#")[0].slice(0, 150);
  };
  window.addEventListener("error", e => fail(e.message));
  window.addEventListener("unhandledrejection", e => fail(e.reason));
  async function waitFor(test, name) {
    const start = performance.now();
    while (!test()) {
      if (performance.now() - start > 15000) throw Error("Timed out waiting for " + name);
      await delay(60);
    }
  }
  const composer = () => document.querySelector(".sciauto-composer-textarea");
  const guide = () => document.querySelector("[data-tutorial-modal]");
  const currentStep = () => guide()?.querySelector('[aria-current="step"]')?.dataset.tourStepDot;
  function key(target, key, ctrlKey = false) {
    target.dispatchEvent(new KeyboardEvent("keydown", {key, ctrlKey, bubbles:true, cancelable:true}));
  }
  async function openGuide(step) {
    key(window, "k", true);
    const search = () => document.querySelector("[data-command-palette] input[role=combobox]");
    await waitFor(search, "Ctrl+K search");
    const input = search();
    input.value = "新手";
    input.dispatchEvent(new Event("input", {bubbles:true}));
    await waitFor(() => document.querySelector('[data-command-palette] [role="option"][aria-selected="true"]')
      ?.textContent.includes("新手指南"), "guide search match");
    key(input, "Enter");
    await waitFor(() => !search() && currentStep() === String(step), "guide step " + (step + 1));
  }
  async function exerciseGuide(draft) {
    await openGuide(status.guides ? 1 : 0);
    if (status.guides) {
      key(window, "ArrowLeft");
      await waitFor(() => currentStep() === "0", "previous guide step");
    }
    const action = guide().querySelector("[data-tour-action]");
    if (!action?.textContent.includes("返回草稿")) throw Error("Tutorial did not recognize draft");
    action.click();
    await waitFor(() => !guide() && composer(), "return to draft");
    if (composer().value !== draft) throw Error("Tutorial replaced draft");
    await openGuide(1);
    key(window, "Escape");
    await waitFor(() => !guide(), "Esc dismissal");
    if (composer()?.value !== draft) throw Error("Draft lost after guide dismissal");
    status.guides++;
  }
  const profilePages = __PROFILE_PAGES__;
  const query = selector => document.querySelector(selector);
  const label = name => query('[aria-label="'+name+'"]');

  async function checkRails() {
    const shell = query(".sciauto-open-shell");
    const center = query(".sciauto-open-center-stage");
    for (const [side, name, selector] of [["right","折叠右栏",".sciauto-open-right-dock"],["left","折叠左栏",".sciauto-open-left-rail"]]) {
      const rail = query(selector), toggle = label(name);
      const collapsed = () => shell.getAttribute("data-" + side + "-collapsed") === "true";
      const original = collapsed();
      for (const hide of [!original, original]) {
        toggle.click();
        await waitFor(() => collapsed() === hide, name);
        if (center.clientWidth < 200 || !center.clientHeight) throw Error("Collapsed grid lost center stage");
        if (!hide && !rail.getClientRects().length) throw Error("Missing expanded rail");
        if (hide) {
          const button = rail.querySelector("button:not(:disabled)");
          button?.focus();
          if (rail.contains(document.activeElement) || rail.getClientRects().length) throw Error("Hidden rail still participates in layout or focus: " + side);
        }
      }
    }
    status.rails = true;
  }

  async function measurePage(path) {
    status.probe = true;
    await waitFor(() => !status.probe, "WebView memory counters");
    const [before, after, dom] = status.reading;
    delete status.reading;
    return {path, before:before.usedSize, used:after.usedSize,
      nodes:dom.nodes, documents:dom.documents, listeners:dom.jsEventListeners};
  }

  async function tab(id, selector) {
    const trigger = query('[data-manuscript-subtab="'+id+'"]');
    if (!trigger) throw Error("Missing tab " + id);
    trigger.click();
    await waitFor(() => query(selector), id);
  }

  async function exerciseManuscript() {
    await tab("shelf", "[data-literature-shelf-panel]");
    const note = "Desktop lifecycle memo";
    // Keep the dataset constant across repetitions so growth isn't new records.
    if (!status.cycles) {
      label("新增精读锚点笔记").click();
      await waitFor(() => label("文献 DOI 或标识"), "add note");
      for (const [key,value] of [["文献 DOI 或标识","10.1038/example"],["方法学摘录或批判笔记",note]]) {
        const input = label(key);
        input.value = value;
        input.dispatchEvent(new Event("input", {bubbles:true}));
        await delay(40);
      }
      label("方法学摘录或批判笔记").closest("form").requestSubmit();
    }
    const stored = () => query("[data-literature-shelf-panel] li")?.textContent.includes(note);
    await waitFor(stored, "memo saved");
    await tab("compile", "[data-manuscript-compiler-panel]");
    const save = [...document.querySelectorAll("[data-manuscript-compiler-panel] button")]
      .find(el => el.textContent === "保存草稿");
    save.click();
    await waitFor(() => query("[data-manuscript-compiler-panel] [role=status]")?.textContent.includes("已保存草稿"), "draft saved");
    await tab("figures", "[data-figure-archive-gallery]");
    await tab("shelf", "[data-literature-shelf-panel]");
    await waitFor(stored, "memo read back");
    status.verifiedNotes = (status.verifiedNotes || 0) + 1;
    await tab("gate", "[data-academic-omnibar]");
  }
  window.addEventListener("DOMContentLoaded", async () => {
    try {
      await waitFor(() => composer() && document.querySelector("[data-session-popover-host]"), "workbench");
      if (!window.sciautoDesktop?.isDesktopApp) throw Error("Missing desktop bridge");
      const draft = "SCIAuto stability fixture 123";
      composer().value = draft;
      composer().dispatchEvent(new Event("input", {bubbles:true}));
      await delay(250);
      await checkRails();
      if (composer()?.value !== draft) throw Error("Draft lost after toggling sidebars");
      const started = performance.now();
      const visits = new Map();
      const tail = [];
      if (profilePages) status.profiles = [];
      let finalPass = false;
      do {
        const cycle = status.cycles + 1;
        const profile = profilePages && (cycle === __FIRST_PROFILE__ || finalPass) ? [] : null;
        await exerciseGuide(draft);
        for (const path of __WORKSPACES__) {
          const start = performance.now();
          history.replaceState(null, "", path);
          window.dispatchEvent(new PopStateEvent("popstate"));
          await waitFor(() => document.querySelector('[data-workspace-surface="' + path + '"]' +
            (path !== "/" ? " .sciauto-workspace-title" : "")), path);
          const times = visits.get(path) || new Map();
          const ms = Math.round(performance.now() - start);
          times.set(ms, (times.get(ms) || 0) + 1);
          visits.set(path, times);
          await delay(400);
          if (path === "/settings" && !document.querySelector('[role="tab"][aria-selected="true"]'))
            throw Error("Settings opened without an active tab");
          if (path === "/manuscript") await exerciseManuscript();
          if (profile || (profilePages && cycle >= __FIRST_PROFILE__ && path === "/")) {
            const sample = await measurePage(path);
            if (profile) profile.push(sample);
            if (path === "/") tail[(cycle - __FIRST_PROFILE__) % __HEAP_TAIL__] = {cycle, ...sample};
          }
          const banner = document.querySelector(".sciauto-banner-error");
          if (banner?.textContent.trim()) throw Error(banner.textContent);
          status.steps++;
        }
        await waitFor(composer, "composer");
        if (composer().value !== draft) throw Error("Draft lost after workspace changes");
        status.nodes = document.getElementsByTagName("*").length;
        status.cycles++;
        if (profile) status.profiles.push(profile);
        if (finalPass) break;
        finalPass = performance.now() - started >= __DURATION_MS__ && (!profilePages || status.profiles.length > 0);
      } while (!finalPass || profilePages);
      // Timings end at DOM readiness, before the deliberate dwell between pages.
      status.workspaceMs = {};
      if (profilePages) status.heapTail = tail.sort((a,b) => a.cycle - b.cycle);
      for (const [path, times] of visits) {
        const bins = [...times.keys()].sort((a,b) => a - b);
        const percentile = q => {
          let remaining = Math.ceil(status.cycles * q);
          return bins.find(ms => (remaining -= times.get(ms)) <= 0);
        };
        status.workspaceMs[path] = {p50: percentile(0.50), p95: percentile(0.95), max: bins.at(-1)};
      }
      status.done = true;
    } catch (error) { fail(error.message); }
  });
})();
