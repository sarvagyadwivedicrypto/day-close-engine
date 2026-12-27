// Day-Close web app. Plain modules, no build step.
// Text always goes in through h(), never as HTML, so an entry cannot inject markup.

const $app = document.getElementById("app");
const $toast = document.getElementById("toast");
const state = { token: sessionStorage.getItem("token"), me: null, masters: null, day: null, view: null };

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...children.flat(9).filter((c) => c != null && c !== false));
  return el;
}

let toastTimer;
function toast(text, kind = "") {
  $toast.textContent = text;
  $toast.className = `show ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($toast.className = ""), 5000);
}

// --- Talking to the server ---------------------------------------------------

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, { method = "GET", body } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (body) headers["Content-Type"] = "application/json";
  const r = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (r.status === 401 && state.token) { signedOut(); throw new ApiError(401, "Please sign in again"); }
  if (!r.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : "Something in this entry is not valid";
    throw new ApiError(r.status, detail);
  }
  return data;
}

// Entries made without a signal wait on the phone. Each keeps its idempotency key, so
// sending it again can never record it twice.
const queue = {
  all: () => JSON.parse(localStorage.getItem("queue") || "[]"),
  save: (items) => localStorage.setItem("queue", JSON.stringify(items)),
  mine: () => queue.all().filter((q) => q.person === state.me?.id),
  drop: (key) => queue.save(queue.all().filter((q) => q.body.idempotency_key !== key)),
  refuse: (key, why) => queue.save(
    queue.all().map((q) => (q.body.idempotency_key === key ? { ...q, refused: why } : q))),
};

const isServerTrouble = (e) => !(e instanceof ApiError) || (e.status >= 500 && e.status !== 503);

async function record(op, payload, label) {
  const body = { idempotency_key: crypto.randomUUID(), op, business_date: state.day, payload };
  try {
    await api("/api/operations", { method: "POST", body });
    toast(`${label} recorded`, "ok");
  } catch (e) {
    if (!isServerTrouble(e)) { toast(e.message, "bad"); return false; }
    queue.save([...queue.all(), { person: state.me.id, label, body }]);
    toast(`No connection. ${label} is saved on this phone and will be sent later.`);
  }
  await render();
  return true;
}

let flushing = false;
async function flush() {
  const waiting = queue.mine().filter((q) => !q.refused);
  if (flushing || !waiting.length) return;
  flushing = true;
  let sent = 0;
  try {
    for (const item of waiting) {
      try {
        await api("/api/operations", { method: "POST", body: item.body });
        queue.drop(item.body.idempotency_key);
        sent += 1;
      } catch (e) {
        if (isServerTrouble(e) || e.status === 401) break;
        queue.refuse(item.body.idempotency_key, e.message);
        toast(`${item.label} was refused: ${e.message}`, "bad");
      }
    }
  } finally { flushing = false; }
  if (sent) { toast(`${sent} saved ${sent === 1 ? "entry" : "entries"} sent`, "ok");
    // Do not redraw over a form that somebody is filling in.
    if (!document.activeElement?.closest("form")) await render();
  }
}
addEventListener("online", flush);
setInterval(flush, 20000);

// --- Words --------------------------------------------------------------------

const WORDS = { pass: "Balanced", accounted: "Accounted for", open: "Unexplained", missing: "Waiting",
  pending: "Rule not confirmed", none: "None today" };
const rupees = (paise) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(paise / 100);
const longDate = (d) => new Date(`${d}T00:00`).toLocaleDateString("en-IN",
  { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const clock = (t) => new Date(t).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
const nameOf = (list, code) => state.masters[list].find((x) => x.code === code)?.name ?? code;
const amount = (n, unit) => `${n} ${Math.abs(n) === 1 ? unit.replace(/s$/, "") : unit}`;
const cap = (status) => h("span", { className: `cap ${status}`, "aria-hidden": "true" });
const word = (status) => h("span", { className: `word ${status}` }, WORDS[status]);

// --- Sign in ------------------------------------------------------------------

function signedOut() {
  state.token = state.me = null;
  sessionStorage.removeItem("token");
  signInPage();
}

async function signInPage() {
  let config = { demo: false, people: [] };
  try { config = await api("/api/config"); } catch { /* offline: the form still shows */ }
  const id = h("input", { name: "person_id", autocomplete: "username", required: true });
  const pin = h("input", { name: "pin", type: "password", inputMode: "numeric", required: true,
    autocomplete: "current-password", minLength: 4 });
  const signIn = async (e) => {
    e.preventDefault();
    try {
      const { token } = await api("/api/login", { method: "POST", body: { person_id: id.value.trim(), pin: pin.value } });
      state.token = token;
      sessionStorage.setItem("token", token);
      location.hash = "";
      await start();
    } catch (err) { toast(err instanceof ApiError ? err.message : "No connection to the server", "bad"); }
  };
  $app.replaceChildren(h("main", { className: "signin stack" },
    h("img", { src: "/static/icon.svg", alt: "" }),
    h("div", {}, h("h1", {}, "Day-Close"), h("p", { className: "soft" }, "Every litre, bottle and crate accounted for, every day.")),
    h("form", { className: "card stack", onsubmit: signIn },
      h("label", {}, "Staff ID", id), h("label", {}, "PIN", pin),
      h("button", { className: "main" }, "Sign in")),
    config.demo && h("section", { className: "card stack" },
      h("div", {}, h("h2", {}, "Demo people"), h("small", {}, "All made up. Every PIN is 2468.")),
      h("div", { className: "people" }, config.people.map((p) => h("button", { type: "button",
        onclick: () => { id.value = p.id; pin.value = ""; pin.focus(); } },
        p.name, h("small", {}, p.roles.join(", "))))))));
}

// --- Page frame ---------------------------------------------------------------

function tabs() {
  const roles = state.me.roles.map((r) => r.role);
  const has = (...names) => names.some((n) => roles.includes(n));
  return [
    (state.me.sees_everything || has("hub_incharge", "plant_supervisor")) && ["board", "Day board", boardPage],
    !has("delivery_person") && ["work", "Entries", workPage],
    !has("delivery_person") && ["journal", "Journal", journalPage],
    ["month", state.me.sees_everything ? "Month" : "My month", monthPage],
  ].filter(Boolean);
}

async function render() {
  if (!state.me) return;
  const available = tabs();
  const wanted = location.hash.slice(1);
  // Overseers start at the board. People who make entries start at their entries.
  const first = state.me.sees_everything ? "board" : available.some((t) => t[0] === "work") ? "work" : available[0][0];
  const [id, , page] = available.find((t) => t[0] === wanted) ?? available.find((t) => t[0] === first);
  let content;
  try { content = await page(); }
  catch (e) {
    if (!state.me) return;
    content = h("p", { className: "card" }, e instanceof ApiError ? e.message
      : "No connection. Your saved entries are safe and will be sent when the signal returns.");
  }
  const held = queue.mine();
  $app.replaceChildren(
    h("header", { className: "top" }, h("div", { className: "bar" },
      h("span", { className: "brandmark" }, h("img", { src: "/static/icon.svg", alt: "" }), "Day-Close"),
      h("nav", { "aria-label": "Main" }, available.map(([key, label]) =>
        h("button", { "aria-current": key === id ? "page" : null, onclick: () => (location.hash = key) }, label))),
      h("div", { className: "who" }, state.me.name, h("small", {}, state.me.roles.map((r) => r.name).join(", "))),
      h("button", { className: "quiet", onclick: async () => {
        await api("/api/logout", { method: "POST" }).catch(() => {}); signedOut(); } }, "Sign out"))),
    h("main", {},
      held.length > 0 && h("section", { className: "card queue stack" },
        h("h2", {}, "Saved on this phone"),
        held.map((q) => h("div", { className: "row spread" },
          h("div", {}, q.label, h("br"), h("small", {}, q.refused ? `Refused: ${q.refused}` : "Waiting for a connection")),
          q.refused && h("button", { onclick: () => { queue.drop(q.body.idempotency_key); render(); } }, "Dismiss"))),
        held.some((q) => !q.refused) && h("button", { onclick: flush }, "Send now")),
      content));
}

const heading = (title, sub) => h("div", { className: "head" },
  h("div", {}, h("h1", {}, title), h("p", { className: "soft" }, sub ?? longDate(state.day))),
  h("label", {}, "Business date", h("input", { type: "date", value: state.day, max: state.me.today,
    onchange: (e) => { if (e.target.value) { state.day = e.target.value; render(); } } })));

// --- Day board ----------------------------------------------------------------

async function boardPage() {
  const d = await api(`/api/days/${state.day}`);
  const opened = new Set([...document.querySelectorAll("details.gate[open]")].map((x) => x.dataset.code));
  const mySites = state.me.roles.filter((r) => ["hub_incharge", "plant_supervisor"].includes(r.role)).map((r) => r.site);
  const canExplain = state.me.operations.includes("explain") && !d.lock;
  return h("div", {}, heading("Day board"), verdict(d),
    h("section", { className: "gates", "aria-label": "Reconciliation gates" },
      d.gates.map((g) => gateRow(g, opened.has(g.code), canExplain))),
    h("div", { className: "cols" },
      h("section", { className: "card" }, h("h2", {}, "Who answers for what"), chargesTable(d.charges)),
      h("section", { className: "card" }, h("h2", {}, "Sign-off"),
        d.sites.map((s) => h("div", { className: "site" },
          h("div", { className: "row spread" },
            h("div", {}, h("h3", {}, s.name), h("small", {}, s.reconciliation_id)),
            s.signed_by ? h("div", { className: "row" }, cap("pass"), h("small", {}, `${s.signed_by}, ${clock(s.signed_at)}`))
              : mySites.includes(s.code) ? h("button", { className: "main", disabled: s.waiting.length > 0,
                onclick: () => act(`/api/days/${state.day}/sites/${s.code}/sign`, `${s.name} signed`) }, `Sign ${s.name}`)
                : h("small", {}, "Not signed")),
          !s.signed_by && s.waiting.length > 0 && h("ul", {}, s.waiting.slice(0, 3).map((w) => h("li", {}, w)),
            s.waiting.length > 3 && h("li", {}, `${s.waiting.length - 3} more`)))))));
}

async function act(path, done) {
  try { await api(path, { method: "POST" }); toast(done, "ok"); }
  catch (e) { toast(e instanceof ApiError ? e.message : "No connection. Try again.", "bad"); }
  await render();
}

function verdict(d) {
  if (d.lock) {
    return h("section", { className: "verdict good" }, h("div", {},
      h("p", {}, d.lock.intact ? "Day locked. Nothing is unexplained." : "Warning: the records no longer match the seal."),
      h("small", {}, `Signed by ${d.lock.by} at ${clock(d.lock.at)}`),
      h("small", { className: "seal" }, `Seal ${d.lock.seal}`)),
      h("button", { onclick: () => print() }, "Print"));
  }
  const open = d.gates.flatMap((g) => g.code === "G11" ? [] : g.lines).filter((x) => x.status === "open").length;
  const waiting = d.gates.some((g) => g.status === "missing");
  const ready = state.me.can_lock && d.blockers.length === 0;
  const title = open ? `${open} ${open === 1 ? "difference has" : "differences have"} no explanation yet`
    : waiting ? "The day is still in progress" : "Everything recorded so far balances";
  const next = ready ? "Every site has signed. Locking closes the day for good."
    : d.blockers.length ? `Before the day can be locked: ${d.blockers[0]}` : "";
  return h("section", { className: `verdict ${open ? "bad" : waiting ? "wait" : "good"}` },
    h("div", {}, h("p", {}, title), next && h("small", {}, next)),
    state.me.can_lock && h("button", { className: "main", disabled: !ready,
      onclick: () => confirm("Lock this day? It cannot be reopened.") && act(`/api/days/${state.day}/lock`, "Day locked") }, "Lock the day"));
}

function gateRow(g, open, canExplain) {
  return h("details", { className: "gate", open: open || g.status === "open", "data-code": g.code },
    h("summary", {}, cap(g.status), h("b", {}, g.code), h("span", { className: "title" }, g.title), word(g.status)),
    h("div", { className: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Where"),
        h("th", { className: "num" }, g.code === "G11" ? "True loss" : "Expected"),
        h("th", { className: "num" }, g.code === "G11" ? "Answered for" : "Actual"),
        h("th", { className: "num" }, "Difference"), h("th", {}, "Result"))),
      h("tbody", {}, g.lines.map((x) => h("tr", { className: x.status },
        h("td", {}, x.label),
        h("td", { className: "num" }, x.expected ?? "–"), h("td", { className: "num" }, x.actual ?? "–"),
        h("td", { className: "num" }, x.expected == null ? "–" : amount(x.difference, x.unit)),
        h("td", {}, word(x.status), x.note && h("span", { className: "note" }, x.note),
          canExplain && x.explainable && explainForm(x))))))));
}

function explainForm(line) {
  const reason = h("input", { placeholder: "What happened?", required: true, minLength: 5, maxLength: 300,
    "aria-label": `Explanation for ${line.label}` });
  return h("form", { className: "explain", onsubmit: (e) => { e.preventDefault();
    record("explain", { line: line.key, quantity: line.difference, reason: reason.value }, "Explanation"); } },
    reason, h("button", {}, "Explain"));
}

function chargesTable(charges) {
  if (!charges.length) return h("p", { className: "soft" }, "Nobody has been charged for this day.");
  return h("div", { className: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["Person", "What"].map((t) => h("th", {}, t)), ["Qty", "Deduction"].map((t) => h("th", { className: "num" }, t)))),
    h("tbody", {}, charges.map((c) => h("tr", {},
      h("td", {}, c.person, h("span", { className: "note" }, c.role)),
      h("td", {}, c.container, h("span", { className: "note" },
        `${c.kind === "shortage" ? "Unexplained shortage" : "Breakage proven by GPS"}, ${c.basis}${c.posted ? "" : " (not posted yet)"}`)),
      h("td", { className: "num" }, c.quantity), h("td", { className: "num" }, rupees(c.amount_paise)))))));
}

// --- Entries ------------------------------------------------------------------

const field = (label, name, attrs = {}) => h("label", {}, label, h("input", { name, required: true, ...attrs }));
const count = (label, name, value = "", attrs = {}) =>
  field(label, name, { type: "number", inputMode: "numeric", min: 0, step: 1, value, ...attrs });
const litres = (label, name) => field(label, name, { type: "number", inputMode: "decimal", min: 0.001, step: 0.001 });
const choose = (label, name, options, attrs = {}) => h("label", {}, label, h("select", { name, required: true, ...attrs },
  options.map(([value, text]) => h("option", { value }, text))));
const pairs = (items) => items.map((x) => [x.code, x.name]);
const group = (title, ...inputs) => h("fieldset", {}, h("legend", {}, title), h("div", { className: "fields" }, inputs));

/** One entry form. `build` turns the form's values into the payload. */
function entry(op, title, body, build, { now = false, note, button = "Record" } = {}) {
  return h("form", { className: `card stack task ${now ? "now" : ""}`, "data-op": op, onsubmit: async (e) => {
    e.preventDefault();
    const submit = e.target.querySelector("button:not([type=button])");
    submit.disabled = true;
    const v = Object.fromEntries(new FormData(e.target));
    const ok = await record(op, build(v), title);
    if (!ok) submit.disabled = false;
  } }, h("div", {}, h("h2", {}, title), note && h("small", {}, note)), body, h("button", { className: now ? "main" : "" }, button));
}

const pick = (v, prefix, { zeros = false } = {}) => Object.fromEntries(Object.entries(v)
  .filter(([k, x]) => k.startsWith(prefix) && x !== "" && (zeros || Number(x) > 0))
  .map(([k, x]) => [k.slice(prefix.length), Number(x)]));

const itemList = (items) => h("ul", { className: "list" }, items.map(([label, n]) => h("li", {}, label, h("b", {}, n))));

async function workPage() {
  const w = await api(`/api/days/${state.day}/work`);
  if (w.locked) return h("div", {}, heading("Entries"), h("p", { className: "card" }, "This day is locked. No more entries can be made for it."));
  const can = (op) => state.me.operations.includes(op);
  const m = state.masters;
  const bottles = m.containers.filter((c) => c.kind === "bottle");
  const crates = m.containers.filter((c) => c.kind === "crate");
  const bottled = m.products.filter((p) => p.bottled);
  const hub = state.me.roles.find((r) => r.role === "hub_incharge")?.site;
  const lot = `${state.day.replaceAll("-", "")}-A`;
  const now = [], other = [];

  if (can("dispatch_confirm")) {
    const trips = [...new Set(w.challans.filter((c) => !c.dispatched).map((c) => c.trip))];
    for (const trip of trips) {
      now.push(entry("dispatch_confirm", `Confirm load ${trip}`, h("div", { className: "stack" },
        w.challans.filter((c) => c.trip === trip).map((c) => h("div", {}, h("h3", {}, nameOf("hubs", c.hub)),
          itemList([...Object.entries(c.products).map(([p, n]) => [nameOf("products", p), n]),
            ...Object.entries(c.crates).map(([p, n]) => [nameOf("containers", p), n])])))),
      () => ({ trip }), { now: true, note: "Check the van against this list. There is nothing to type.", button: "The load is right" }));
    }
  }

  if (can("hub_receipt")) {
    for (const c of w.challans.filter((x) => x.hub === hub && x.dispatched && !x.received)) {
      now.push(entry("hub_receipt", `Receive ${c.trip}`, h("div", { className: "stack" },
        group("Products", Object.entries(c.products).map(([p, n]) => count(nameOf("products", p), `p:${p}`, n))),
        Object.keys(c.crates).length > 0 && group("Crates", Object.entries(c.crates).map(([p, n]) => count(nameOf("containers", p), `c:${p}`, n)))),
      (v) => ({ trip: c.trip, hub, products: pick(v, "p:", { zeros: true }), crates: pick(v, "c:", { zeros: true }) }),
      { now: true, note: "Filled in from the challan. Change a number only if the count is different.", button: "Confirm receipt" }));
    }
    for (const r of w.routes.filter((x) => x.hub === hub && !x.returned)) {
      const used = bottles.filter((b) => Object.keys(r.issued).some((p) => m.products.find((x) => x.code === p).container === b.code));
      now.push(entry("route_return", `Return from ${nameOf("routes", r.route)}`, h("div", { className: "stack" },
        used.map((b) => group(b.name,
          count("Brought back", `${b.code}|returned`), count("Broken, of those", `${b.code}|broken`, 0),
          count("Held for exchange", `${b.code}|in_exchange`, 0), count("Older ones collected", `${b.code}|recovered`, 0),
          count("Damaged by customer", `${b.code}|customer_damaged`, 0), count("Broken on route", `${b.code}|proven_broken`, 0),
          field("GPS evidence", `${b.code}|evidence`, { required: false }))),
        group("Undelivered, still full", Object.keys(r.issued).map((p) => count(nameOf("products", p), `u:${p}`, 0)))),
      (v) => ({ hub, route: r.route, person: r.person, undelivered: pick(v, "u:"),
        containers: Object.fromEntries(used.map((b) => [b.code, {
          ...Object.fromEntries(["returned", "broken", "in_exchange", "recovered", "customer_damaged", "proven_broken"]
            .map((k) => [k, Number(v[`${b.code}|${k}`])])), evidence: v[`${b.code}|evidence`] }])) }),
      { now: true, note: `${r.person_name}. Taken out: ${Object.entries(r.issued).map(([p, n]) => `${n} ${nameOf("products", p)}`).join(", ")}` }));
    }
    const free = m.routes.filter((r) => r.hub === hub && !w.routes.some((x) => x.route === r.code));
    if (free.length) other.push(entry("route_issue", "Issue to a route", h("div", { className: "stack" },
      group("Who and where", choose("Route", "route", pairs(free)),
        choose("Delivery person", "person", m.delivery_people.filter((p) => p.hub === hub).map((p) => [p.id, p.name]))),
      group("Bottles taken out", bottled.map((p) => count(p.name, `p:${p.code}`, 0)))),
    (v) => ({ hub, route: v.route, person: v.person, products: pick(v, "p:") })));
    if (!w.empties.some((e) => e.hub === hub)) other.push(entry("empties_dispatch", "Send empties to the plant",
      group("On the van", m.containers.map((c) => count(c.name, `c:${c.code}`, 0))),
      (v) => ({ trip: "RETURN-1", hub, containers: pick(v, "c:") })));
    if (!w.counted.includes(hub)) other.push(entry("hub_count", "Closing count", h("div", { className: "stack" },
      group("Bottles and crates, full or empty", m.containers.map((c) => count(c.name, `c:${c.code}`))),
      group("Full products left", m.products.map((p) => count(p.name, `p:${p.code}`, 0)))),
    (v) => ({ hub, containers: pick(v, "c:", { zeros: true }), products: pick(v, "p:", { zeros: true }) }),
    { note: "Count what is really there. The expected number is shown only after you record yours." }));
  }

  if (can("empties_receipt")) {
    for (const e of w.empties.filter((x) => !x.received)) {
      now.push(entry("empties_receipt", `Empties from ${nameOf("hubs", e.hub)}`,
        group("Received", Object.entries(e.containers).map(([c, n]) => count(nameOf("containers", c), `c:${c}`, n))),
        (v) => ({ trip: e.trip, from_hub: e.hub, containers: pick(v, "c:", { zeros: true }) }),
        { now: true, note: "Filled in from the hub's entry. Change a number only if the count is different.", button: "Confirm receipt" }));
    }
    const due = m.vendors.flatMap((v) => ["morning", "evening"].map((s) => [`${v.code}:${s}`, `${v.name}, ${s}`]))
      .filter(([k]) => !w.collected.includes(k));
    if (due.length) other.push(entry("milk_collection", "Milk collection", h("div", { className: "stack" },
      group("Vendor", choose("Vendor and shift", "vs", due),
        choose("Milk", "purity", [["accepted", "Accepted"], ["rejected", "Rejected"], ["no_supply", "No supply"]])),
      group("Readings", ...[["Measured litres", "litres"], ["Litres on slip", "slip_litres"], ["Fat %", "fat"], ["SNF %", "snf"]]
        .map(([l, n]) => field(l, n, { type: "number", inputMode: "decimal", min: 0, step: 0.01, required: false })),
      field("Time", "collected_at", { type: "time", required: false }))),
    (v) => { const [vendor, shift] = v.vs.split(":");
      const p = { vendor, shift, purity: v.purity };
      if (v.purity !== "no_supply") for (const k of ["litres", "slip_litres", "fat", "snf", "collected_at"]) if (v[k]) p[k] = v[k];
      return p; }, { note: `${due.length} still to record today` }));
    other.push(entry("milk_draw", "Milk drawn for packing", group("Lot", field("Lot code", "lot", { value: lot }), litres("Litres", "litres")), (v) => v));
    const unwashed = m.containers.filter((c) => !w.washed.includes(c.code));
    if (unwashed.length) other.push(entry("wash", "Plant wash",
      group("Result", choose("Container", "container", pairs(unwashed)), count("Washed", "washed"), count("Broken", "broken", 0)),
      (v) => ({ container: v.container, washed: Number(v.washed), broken: Number(v.broken) })));
  }

  if (can("dispatch")) {
    other.push(entry("dispatch", "Load the van", h("div", { className: "stack" },
      group("Trip", field("Trip name", "trip", { value: `VAN-${new Set(w.challans.map((c) => c.trip)).size + 1}` })),
      group("Loaded in total", bottled.map((p) => count(p.name, `t:${p.code}`, 0))),
      m.hubs.map((x) => group(`For ${x.name}`, bottled.map((p) => count(p.name, `${x.code}|p:${p.code}`, 0)),
        crates.map((c) => count(c.name, `${x.code}|c:${c.code}`, 0))))),
    (v) => ({ trip: v.trip, loaded: pick(v, "t:"), loads: m.hubs.map((x) => ({ hub: x.code,
      products: pick(v, `${x.code}|p:`), crates: pick(v, `${x.code}|c:`) })).filter((l) => Object.keys({ ...l.products, ...l.crates }).length) }),
    { note: "The hub loads have to add up to the total." }));
    other.push(entry("packaging", "Packaging", group("Packed", field("Lot code", "lot", { value: lot }),
      choose("Product", "product", pairs(bottled)), count("Units", "units", "", { min: 1 })), (v) => ({ ...v, units: Number(v.units) })));
  }
  if (can("milk_loss")) other.push(entry("milk_loss", "Milk loss", group("Loss", field("Lot code", "lot", { value: lot }),
    litres("Litres", "litres"), field("Reason", "reason", { minLength: 5 })), (v) => v));
  if (can("production")) other.push(entry("production", "Production", group("Made", field("Lot code", "lot", { value: lot }),
    choose("Product", "product", pairs(m.products.filter((p) => !p.bottled))), litres("Milk used, litres", "milk_litres"),
    litres("Output", "output")), (v) => v));
  if (can("opening_balance")) other.push(entry("opening_balance", "Opening balance",
    group("Stock on the first day", choose("Container", "container", pairs(m.containers)),
      choose("Held by", "hub", [["", "Customers"], ...pairs(m.hubs)], { required: false }), count("Quantity", "quantity")),
    (v) => ({ container: v.container, hub: v.hub || null, quantity: Number(v.quantity) }),
    { note: "Only for the first day of use." }));

  return h("div", {}, heading("Entries"),
    now.length > 0 && h("section", { className: "stack" }, h("h2", {}, "Waiting for you"), h("div", { className: "tasks" }, now)),
    other.length > 0 && h("section", { className: "stack later" }, h("h2", {}, "Record"), h("div", { className: "tasks" }, other)),
    !now.length && !other.length && h("p", { className: "card" }, can("dispatch_confirm")
      ? "Nothing is waiting for you. A new load will show up here." : "There is nothing for you to enter. Explain differences on the day board."));
}

// --- Journal ------------------------------------------------------------------

async function journalPage() {
  const rows = await api(`/api/days/${state.day}/journal`);
  const reverse = (row) => {
    const reason = prompt(`Reverse "${row.label}"? The original stays in the journal. Why is it wrong?`);
    if (reason) record("reverse", { event_id: row.id, reason }, "Reversal");
  };
  return h("div", {}, heading("Journal"), h("section", { className: "card" },
    !rows.length && h("p", { className: "soft" }, "Nothing has been recorded for this day."),
    rows.map((r) => h("article", { className: `entry ${r.reversed ? "reversed" : ""}` },
      h("div", { className: "row spread" },
        h("div", { className: "row" }, cap(r.status === "refused" ? "open" : r.reversed ? "none" : "pass"), h("h3", {}, r.label),
          h("small", {}, `#${r.id}`)),
        h("small", {}, `${r.by}, ${clock(r.at)}`)),
      r.reason && h("p", { className: "why" }, `Refused: ${r.reason}`),
      h("div", { className: "row actions" },
        h("details", {}, h("summary", { className: "plain" }, h("small", {}, "Details")), h("p", { className: "seal" }, JSON.stringify(r.payload))),
        r.reversible && h("button", { className: "quiet", onclick: () => reverse(r) }, "Reverse this entry"))))));
}

// --- Month --------------------------------------------------------------------

async function monthPage() {
  const month = state.day.slice(0, 7);
  const rows = await api(`/api/months/${month}`);
  const title = new Date(`${month}-01T00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
  return h("div", {}, heading(state.me.sees_everything ? "Month" : "My month", title), h("section", { className: "card" },
    !rows.length ? h("p", { className: "soft" }, "No shortages have been posted this month.")
      : h("div", { className: "scroll" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Person"), ["Bottles short", "Broken, proven", "Crates short", "Deduction", "Score"]
          .map((t) => h("th", { className: "num" }, t)))),
        h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, r.person, h("span", { className: "note" }, r.role)),
          [r.bottles_short, r.proven_broken, r.crates_short, rupees(r.amount_paise), r.penalty ?? "Not set"]
            .map((x) => h("td", { className: "num" }, x))))))),
    h("p", { className: "soft" }, h("small", {}, "Shortages are posted when a site signs its day. Score: 1 to 5 bottles −2, 6 to 10 −4, 11 or more −6."))));
}

// --- Start --------------------------------------------------------------------

async function start() {
  state.me = await api("/api/me");
  state.masters = await api("/api/masters");
  state.day ??= state.me.today;
  await render();
  flush();
}

addEventListener("hashchange", () => { render(); scrollTo(0, 0); });
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
if (state.token) start().catch(() => state.token && signInPage()); else signInPage();
