// The testing guide in a preview. show.py fills in GUIDE_DATA, and puts this file in the built page.
// All text goes in as text, never as HTML, and the shadow root keeps the styles of app and guide apart.
((guide) => {
  if (window.top !== window) return; // A page inside the app's page needs no second guide.

  const KEY = `buildmax-guide ${guide.feature} ${guide.version}`;
  const SIGNS = { pass: "✓", fail: "✕", before: "✓", "": "" };
  const WORDS = { pass: "passed", fail: "FAILED", before: "passed before", "": "not checked" };
  const page = Boolean(guide.commands); // A tool has no page of its own, so the guide is the page.
  const first = Math.max(0, guide.steps.findIndex((step) => !step.before));
  let saved = { at: first, hidden: false, away: false, marks: {}, comments: {} };
  try {
    saved = { ...saved, ...JSON.parse(localStorage.getItem(KEY)) };
  } catch {} // Without storage, the guide works until the page is left.
  const save = () => {
    try {
      localStorage.setItem(KEY, JSON.stringify(saved));
    } catch {}
  };
  addEventListener("pagehide", save); // Also when the app cleared its storage, as at a log out.

  const make = (tag, attributes = {}, ...inside) => {
    const element = document.createElement(tag);
    for (const [name, value] of Object.entries(attributes)) {
      if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
      else if (value !== false) element.setAttribute(name, value === true ? "" : value);
    }
    element.append(...inside);
    return element;
  };
  // Commands stand between backticks.
  const words = (text) =>
    text.split("`").map((part, index) => (index % 2 ? make("code", {}, part) : part));
  const mark = (index) => saved.marks[index] || (guide.steps[index].before ? "before" : "");
  const isDone = (index) => mark(index) !== "";

  const results = () =>
    [
      `/buildmax:accept ${guide.feature} ${guide.version}`,
      ...guide.steps.flatMap((step, index) => {
        const comment = (saved.comments[index] || "").trim().replace(/\s*\n\s*/g, " / ");
        const line = `Step ${index + 1}, ${WORDS[mark(index)]}: ${step.do}`;
        return comment ? [line, `  Comment: ${comment}`] : [line];
      }),
    ].join("\n");

  const status = make("p", { role: "status" });
  const body = make("div", { class: "body" });
  const progress = make("span", { class: "progress" });
  const copyButton = make("button", { class: "copy", onclick: copy }, "Copy results");
  const byHand = make("textarea", { readonly: true, rows: 5, "aria-label": "Results to copy" });
  const panel = make(
    "section",
    { class: "panel", "aria-label": "Testing guide" },
    make(
      "header",
      {},
      make("h2", {}, "Testing guide"),
      make("span", { class: "version" }, `${guide.feature} · ${guide.version.slice(0, 7)}`),
      ...(page
        ? []
        : [
            make("button", { class: "icon", "aria-label": "Move the guide", onclick: move }, "⇄"),
            make("button", { class: "icon", "aria-label": "Hide the guide", onclick: hide }, "–"),
          ]),
    ),
    body,
    make("footer", {}, progress, copyButton),
    status,
    byHand,
  );
  const opener = make("button", { class: "opener", onclick: hide });

  function move() {
    saved.away = !saved.away;
    show();
  }

  function hide() {
    saved.hidden = !saved.hidden;
    show();
    (saved.hidden ? opener : panel.querySelector("[aria-label='Hide the guide']")).focus();
  }

  function go(index, focus) {
    saved.at = index;
    show();
    if (focus) body.querySelector(focus)?.focus();
  }

  function choose(value) {
    const index = saved.at;
    saved.marks[index] = saved.marks[index] === value ? "" : value;
    const next = guide.steps.findIndex((_, other) => other > index && !isDone(other));
    if (saved.marks[index] === "pass" && next > 0) go(next, ".marks .pass");
    else go(index, saved.marks[index] === "fail" ? "textarea" : `.marks .${value}`);
  }

  async function copy() {
    save();
    byHand.style.display = "none";
    try {
      await navigator.clipboard.writeText(results());
      status.textContent = "Copied. Paste it into Claude Code.";
    } catch {
      byHand.style.display = "block";
      byHand.value = results();
      byHand.focus();
      byHand.select();
      status.textContent = "Copy this text, and paste it into Claude Code.";
    }
  }

  function show() {
    save();
    const at = Math.min(saved.at, guide.steps.length - 1);
    const step = guide.steps[at];
    const done = guide.steps.filter((_, index) => isDone(index)).length;
    panel.hidden = saved.hidden;
    opener.hidden = !saved.hidden;
    host.dataset.away = saved.away;
    progress.textContent = `${done} of ${guide.steps.length} checked`;
    opener.textContent = `Testing guide, ${done} of ${guide.steps.length}`;
    copyButton.classList.toggle("ready", done === guide.steps.length);
    status.textContent = "";
    byHand.style.display = "none";
    const button = (value, text) =>
      make(
        "button",
        { class: value, "aria-pressed": String(mark(at) === value), onclick: () => choose(value) },
        make("span", { "aria-hidden": "true" }, `${SIGNS[value]} `),
        text,
      );
    body.replaceChildren(
      ...(page
        ? [make("p", {}, "First, type this in a terminal:"), make("pre", {}, guide.commands.join("\n"))]
        : []),
      make(
        "nav",
        { "aria-label": "Steps" },
        ...guide.steps.map((_, index) =>
          make(
            "button",
            {
              class: `step ${mark(index)}`,
              "aria-label": `Step ${index + 1}, ${WORDS[mark(index)].toLowerCase()}`,
              "aria-current": index === at && "step",
              onclick: () => go(index, `.step:nth-child(${index + 1})`),
            },
            SIGNS[mark(index)] || String(index + 1),
          ),
        ),
      ),
      make("p", { class: "do" }, make("b", {}, `${at + 1}. `), ...words(step.do)),
      make("p", { class: "see" }, make("b", {}, "You should see: "), ...words(step.see)),
      ...(mark(at) === "before"
        ? [make("p", { class: "note" }, "It passed before. Check it again only if you want to.")]
        : []),
      ...(step.said ? [make("p", { class: "note" }, `Last time you said: ${step.said}`)] : []),
      make("div", { class: "marks" }, button("pass", "Pass"), button("fail", "Fail")),
      make("label", { for: "comment" }, mark(at) === "fail" ? "What went wrong?" : "Comment (optional)"),
      comment(at),
      ...(guide.tested.length
        ? [
            make(
              "details",
              {},
              make("summary", {}, "Checked by automated tests"),
              ...guide.tested.map((each) => make("p", {}, make("b", {}, `${each.covers}: `), each.why)),
            ),
          ]
        : []),
    );
  }

  function comment(at) {
    const field = make("textarea", {
      id: "comment",
      rows: 2,
      oninput: () => {
        saved.comments[at] = field.value;
        save();
      },
    });
    field.value = saved.comments[at] || "";
    return field;
  }

  const styles = new CSSStyleSheet(); // Unlike a style element, security rules allow this.
  styles.replaceSync(`
    :host { all: initial; position: fixed; z-index: 2147483647; right: 16px; bottom: 16px;
      color-scheme: light dark; --back: #fff; --text: #1c1c1f; --soft: #5b5b66; --line: #d4d4dc;
      --field: #f5f5f8; --main: #3a3ad6; --on: #fff; --good: #147a3d; --bad: #c0262d; }
    :host([data-away="true"]) { right: auto; left: 16px; }
    * { box-sizing: border-box; font: 14px/1.45 system-ui, sans-serif; color: inherit; }
    [hidden] { display: none !important; }
    .panel, .opener { background: var(--back); color: var(--text); border: 1px solid var(--line);
      box-shadow: 0 6px 24px #0003; }
    .panel { width: 328px; max-height: calc(100vh - 32px); border-radius: 12px; overflow: auto;
      overscroll-behavior: contain; }
    header, footer { display: flex; align-items: center; gap: 8px; padding: 8px 12px; }
    header { padding-right: 6px; border-bottom: 1px solid var(--line); }
    h2, p, pre { margin: 0; }
    h2, b { font-weight: 600; }
    .version { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
      font-size: 12px; color: var(--soft); }
    .body { display: grid; gap: 10px; padding: 12px; }
    .body p { overflow-wrap: anywhere; }
    button { min-height: 32px; padding: 4px 12px; border: 1px solid var(--line); border-radius: 8px;
      background: var(--back); cursor: pointer; }
    button:hover { background: var(--field); }
    :focus-visible { outline: 2px solid var(--main); outline-offset: 2px; }
    .icon { width: 32px; padding: 0; border-color: transparent; color: var(--soft); }
    nav { display: flex; flex-wrap: wrap; gap: 6px; }
    .step { width: 32px; padding: 0; border-radius: 20px; }
    .step[aria-current] { border-color: var(--main); box-shadow: inset 0 0 0 1px var(--main); }
    .step.pass, .step.before { color: var(--good); font-weight: 700; }
    .step.fail { color: var(--bad); font-weight: 700; }
    .see, .note, label, summary, details p, .progress { color: var(--soft); }
    .see b { color: var(--text); }
    .marks { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
    .marks button { min-height: 36px; font-weight: 600; }
    .pass:not(.step) { color: var(--good); }
    .fail:not(.step) { color: var(--bad); }
    .marks .pass[aria-pressed="true"] { background: var(--good); border-color: var(--good); color: var(--on); }
    .marks .fail[aria-pressed="true"] { background: var(--bad); border-color: var(--bad); color: var(--on); }
    label { margin-bottom: -6px; font-size: 12px; }
    textarea { width: 100%; padding: 6px 8px; border: 1px solid var(--line); border-radius: 8px;
      background: var(--field); resize: vertical;
      field-sizing: content; min-height: 52px; max-height: 128px; }
    code, pre { font-family: ui-monospace, monospace; font-size: 13px; background: var(--field); }
    code { padding: 1px 4px; border-radius: 4px; }
    pre { padding: 10px; border-radius: 8px; white-space: pre-wrap; overflow-wrap: anywhere; }
    summary { cursor: pointer; font-size: 12px; }
    details p { margin-top: 6px; font-size: 12px; }
    footer { justify-content: space-between; border-top: 1px solid var(--line); }
    .copy.ready { background: var(--main); border-color: var(--main); color: var(--on); font-weight: 600; }
    [role="status"]:not(:empty) { padding: 0 12px 10px; }
    .panel > textarea { display: none; width: calc(100% - 24px); margin: 0 12px 12px; }
    .opener { border-radius: 20px; padding: 6px 14px; }
    @media (max-width: 480px) {
      :host, :host([data-away="true"]) { left: 8px; right: 8px; bottom: 8px; }
      :host([data-away="true"]) { top: 8px; bottom: auto; }
      .panel { width: auto; max-height: 60vh; }
      .opener { display: block; margin-left: auto; }
      .icon, .step, button { min-height: 40px; min-width: 40px; }
      textarea { font-size: 16px; }
    }
    @media (prefers-color-scheme: dark) {
      :host { --back: #1f1f24; --text: #f1f1f4; --soft: #b0b0bc; --line: #45454f; --field: #2a2a31;
        --main: #a5a5ff; --on: #16161a; --good: #5fd38a; --bad: #ff8a8a; }
    }
    ${page ? ":host { position: static; } .panel { width: auto; max-width: 640px; margin: 24px auto; }" : ""}
  `);
  const host = make("buildmax-guide");
  const root = host.attachShadow({ mode: "open" });
  root.adoptedStyleSheets = [styles];
  root.append(panel, opener);
  // The app does not hear what happens in the guide, such as a key that is one of its shortcuts.
  for (const type of ["keydown", "keyup", "keypress", "pointerdown", "mousedown", "click", "input"])
    host.addEventListener(type, (event) => event.stopPropagation());
  show();
  (page ? document.body : document.documentElement).append(host);
})(GUIDE_DATA);
