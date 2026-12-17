const activeFilters = new Set(["ACARS", "CPDLC", "ADSC", "CM", "X25", "XID", "NOTAG"]);
let hasMsgOnly = false;

function toggleMode(btn) {
  const mode = btn.dataset.mode;
  if (activeFilters.has(mode)) {
    activeFilters.delete(mode);
    btn.classList.add("inactive");
  } else {
    activeFilters.add(mode);
    btn.classList.remove("inactive");
  }
  applyFilter();
}

function toggleHasMsg(btn) {
  hasMsgOnly = !hasMsgOnly;
  btn.classList.toggle("inactive", !hasMsgOnly);
  applyFilter();
}

function applyFilter() {
  const tbody = document.getElementById("body");
  const rows = tbody.querySelectorAll("tr[data-mode-key]");
  rows.forEach(tr => {
    const mk     = tr.dataset.modeKey;
    const modeOk = activeFilters.has(mk);
    const msgOk  = !hasMsgOnly || tr.dataset.hasMsg === "1";
    const visible = modeOk && msgOk;
    tr.style.display = visible ? "" : "none";
    if (!visible && tr.classList.contains("detail-row") && tr.classList.contains("open")) {
      tr.classList.remove("open");
      const prev = tr.previousElementSibling;
      if (prev && prev.classList.contains("data-row")) prev.classList.remove("open");
    }
  });
}

const tbody  = document.getElementById("body");
const dot    = document.getElementById("dot");
const slabel = document.getElementById("slabel");
const cntEl  = document.getElementById("count");

let total = 0;

function addRow(m, prepend, flash, countThis = true) {
  const { row, det } = buildRow(m, flash, false);

  const modeOk = activeFilters.has(getModeKey(m));
  const msgOk  = !hasMsgOnly || !!m.msg;
  const visible = modeOk && msgOk;

  if (!visible) {
    row.style.display = "none";
    det.style.display = "none";
  }

  if (prepend) {
    tbody.prepend(det);
    tbody.prepend(row);
    if (flash && visible) row.addEventListener("animationend", () => row.classList.remove("new"), { once: true });
  } else {
    tbody.appendChild(row);
    tbody.appendChild(det);
  }

  if (countThis) total++;
  cntEl.textContent = total + " MSG";

  while (tbody.children.length > 600) {
    tbody.removeChild(tbody.lastChild);
    tbody.removeChild(tbody.lastChild);
  }
}

let ramLoaded  = false;
let pendingSse = [];

tbody.innerHTML = "";
total = 0;
cntEl.textContent = "0 MSG";

fetch("/api/ram")
  .then(r => r.json())
  .then(data => {
    data.slice().reverse().forEach(m => addRow(m, true, false, false));
    total = data.length;
    cntEl.textContent = total + " MSG";

    ramLoaded = true;
    pendingSse.forEach(m => addRow(m, true, true, true));
    pendingSse = [];
  });

window.addEventListener("pageshow", e => {
  if (e.persisted) location.reload();
});
window.addEventListener("pagehide", () => {
  try { es.close(); } catch (_) {}
});

const es = new EventSource("/stream");
es.onopen = () => {
  dot.classList.add("live");
  slabel.textContent = "LIVE";
};
es.onmessage = e => {
  const m = JSON.parse(e.data);
  if (!ramLoaded) {
    pendingSse.push(m);
  } else {
    addRow(m, true, true, true);
  }
};
es.onerror = () => {
  dot.classList.remove("live");
  slabel.textContent = "RECONNECTING";
};
