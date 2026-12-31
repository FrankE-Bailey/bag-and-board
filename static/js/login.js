// The login page, shown in place of the app to a device without a key. It stands alone: nothing else is served until then.
const $ = (id) => document.getElementById(id);
const says = $("says");

async function ask(body) {
  const r = await fetch("/api/login", body ? {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || "Something went wrong (" + r.status + ")");
  return d;
}

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const go = $("go"), pw = $("password");
  go.disabled = true; says.textContent = "";
  try {
    await ask({password: pw.value, keep: $("keep").checked});
    location.reload();  // the same address, so the page that was wanted opens
  } catch (err) {
    says.textContent = err.message;
    go.disabled = false; pw.select(); pw.focus();
  }
});

// scanned from a QR code: its code is taken out of the address before anything else, as it's only good once
async function start() {
  const code = location.hash.startsWith("#pair=") ? location.hash.slice(6) : "";
  let scanned = "";
  if (code) {
    history.replaceState(null, "", "/#/");
    try { await ask({code}); location.reload(); return; } catch (err) { scanned = err.message; }
  }
  try {
    says.textContent = scanned;
    const {ready} = await ask();
    $("form").hidden = !ready;
    $("unset").hidden = ready;
    if (ready) $("password").focus();
  } catch (err) { says.textContent = err.message; }
}
start();
// scanned while this page is open already: only the end of the address changes, so the browser doesn't load the page again
addEventListener("hashchange", () => { if (location.hash.startsWith("#pair=")) start(); });
