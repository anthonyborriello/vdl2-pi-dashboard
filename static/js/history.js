const PER_PAGE = 100;
let currentPage = 1;
let totalRows   = 0;

function getFilters() {
  return {
    src:     document.getElementById("f-src").value.trim(),
    dst:     document.getElementById("f-dst").value.trim(),
    reg:     document.getElementById("f-reg").value.trim(),
    flight:  document.getElementById("f-flight").value.trim(),
    text:    document.getElementById("f-text").value.trim(),
    mode:    document.getElementById("f-mode").value,
    freq:    document.getElementById("f-freq").value,
    dir:     document.getElementById("f-dir").value,
    from:    document.getElementById("f-from").value,
    to:      document.getElementById("f-to").value,
    order:   document.getElementById("f-order").value,
    has_msg: document.getElementById("f-hasmsg").checked ? "1" : "",
  };
}

function resetFilters() {
  ["f-src", "f-dst", "f-reg", "f-flight", "f-text"].forEach(id => document.getElementById(id).value = "");
  ["f-mode", "f-freq", "f-dir", "f-order"].forEach(id => document.getElementById(id).selectedIndex = 0);
  document.getElementById("f-from").value     = "";
  document.getElementById("f-to").value       = "";
  document.getElementById("f-hasmsg").checked = false;
  search(1);
}

function changePage(delta) {
  const newPage = currentPage + delta;
  if (newPage < 1) return;
  const totalPages = Math.ceil(totalRows / PER_PAGE);
  if (newPage > totalPages) return;
  search(newPage);
}

async function search(page) {
  currentPage = page || 1;
  const f = getFilters();
  const params = new URLSearchParams({
    page: currentPage,
    per_page: PER_PAGE,
    ...f
  });

  document.getElementById("loading").classList.add("show");

  const res  = await fetch("/api/search?" + params);
  const data = await res.json();

  document.getElementById("loading").classList.remove("show");

  totalRows = data.total;
  const totalPages = Math.max(1, Math.ceil(totalRows / PER_PAGE));

  document.getElementById("page-info").textContent =
    "Page " + currentPage + " / " + totalPages + "  (" + totalRows.toLocaleString() + " results)";
  document.getElementById("btn-prev").disabled = (currentPage <= 1);
  document.getElementById("btn-next").disabled = (currentPage >= totalPages);

  const tbody = document.getElementById("body");
  tbody.innerHTML = "";

  data.rows.forEach(m => {
    const { row, det } = buildRow(m, false, true);
    tbody.appendChild(row);
    tbody.appendChild(det);
  });

  document.querySelector(".table-wrap").scrollTop = 0;
  document.getElementById("db-count").textContent = "DB: " + data.db_total.toLocaleString() + " rows";
}

document.querySelectorAll(".filters input").forEach(el => {
  el.addEventListener("keydown", e => {
    if (e.key === "Enter") search(1);
  });
});

search(1);
