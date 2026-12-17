function esc(s) {
  return String(s ?? "")
    .replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
    .replace(/"/g,"&quot;");
}

function getModeKey(m) {
  const mode = (m.mode || "").toUpperCase();
  if (mode === "ACARS") return "ACARS";
  if (mode === "CPDLC") return "CPDLC";
  if (mode === "ADSC")  return "ADSC";
  if (mode === "CM")    return "CM";
  if (mode === "X25")   return "X25";
  if (mode === "XID")   return "XID";
  return "NOTAG";
}

function freqColor(hz) {
  const mhz = hz / 1e6;
  if (mhz >= 136.970) return 'var(--accent)';
  if (mhz >= 136.870) return 'var(--accent2)';
  if (mhz >= 136.820) return 'var(--purple)';
  if (mhz >= 136.770) return 'var(--accent2)';
  return 'var(--purple)';
}

function modeBadge(mode) {
  if (mode === "ACARS") return '<span class="badge b-acars">ACARS</span>';
  if (mode === "CPDLC") return '<span class="badge b-cpdlc">CPDLC</span>';
  if (mode === "ADSC")  return '<span class="badge b-adsc">ADS-C</span>';
  if (mode === "CM")    return '<span class="badge b-cm">CM</span>';
  if (mode === "X25")   return '<span class="badge b-x25">X.25</span>';
  if (mode === "XID")   return '<span class="badge b-xid">XID</span>';
  return '<span class="badge b-other">' + esc(mode || "—") + '</span>';
}

function reasmBadge(reasm) {
  const r = (reasm || "").toLowerCase();
  if (r === "complete")        return '<span class="reasm-badge reasm-ok" title="Reassembly: complete">FULL</span>';
  if (r === "in progress")     return '<span class="reasm-badge reasm-part" title="Reassembly: in progress">PARTIAL</span>';
  if (r === "out of sequence") return '<span class="reasm-badge reasm-part" title="Reassembly: out of sequence">OOO</span>';
  if (r === "duplicate")       return '<span class="reasm-badge reasm-dim" title="Reassembly: duplicate">DUP</span>';
  return "";
}

function formatAddrCell(addr, isAircraft, gs) {
  if (isAircraft) {
    return '<a href="https://globe.adsbexchange.com/?icao=' + esc(addr).toLowerCase() +
      '" target="_blank" onclick="event.stopPropagation()" style="color:inherit;text-decoration:none;">' +
      esc(addr) + '</a>';
  }
  if (gs && gs.label) {
    const cls = gs.op === "ARINC" ? "gs-arinc" : (gs.op === "SITA" ? "gs-sita" : "gs-other");
    const tip = (gs.op ? gs.op + " — " : "") + (gs.full || gs.label);
    return '<span class="addr-cell"><span>' + esc(addr) + '</span>' +
      '<span class="gs-badge ' + cls + '" title="' + esc(tip) + '">' + esc(gs.label) + '</span></span>';
  }
  return esc(addr);
}

function formatRegCell(reg, regDb, ac) {
  const regText = reg || "";
  const acType  = ac && ac.type_code ? ac.type_code : "";
  if (!regText && !acType) return "";

  const tipParts = [];
  if (ac) {
    if (ac.owner) tipParts.push(ac.owner);
    else if (ac.op) tipParts.push(ac.op);
    if (ac.mfg && ac.model) {
      const mfgUp = ac.mfg.toUpperCase();
      const modUp = ac.model.toUpperCase();
      tipParts.push(modUp.includes(mfgUp) ? ac.model : (ac.mfg + " " + ac.model));
    } else if (ac.mfg || ac.model) {
      tipParts.push(ac.model || ac.mfg);
    }
  }
  if (regDb) tipParts.push("from BaseStation.sqb");
  const tip = tipParts.join(" — ");

  const regSpan = regText
    ? '<span class="' + (regDb ? "reg-from-db" : "") + '"' +
      (tip ? ' title="' + esc(tip) + '"' : '') + '>' + esc(regText) + '</span>'
    : '';
  const typeSpan = acType
    ? '<span class="ac-badge"' + (tip ? ' title="' + esc(tip) + '"' : '') + '>' + esc(acType) + '</span>'
    : '';

  return (regSpan && typeSpan)
    ? '<span class="reg-cell">' + regSpan + typeSpan + '</span>'
    : (regSpan || typeSpan);
}

function fallbackCopy(text, onDone) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    onDone();
  } catch (e) {}
  document.body.removeChild(ta);
}

function copyRawJson(btn) {
  const pre = btn.closest(".raw-box").querySelector("pre");
  const text = pre ? pre.textContent : "";
  if (!text) return;

  const done = () => {
    btn.textContent = "COPIED!";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.textContent = "COPY JSON";
      btn.classList.remove("copied");
    }, 1400);
  };

  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}

function buildDetailHtml(m) {
  const msgText = m.msg ?? "";
  let rawObj = m.raw;
  try {
    rawObj = (typeof m.raw === "string") ? JSON.parse(m.raw) : m.raw;
  } catch (e) {}

  const msgBoxHtml = msgText
    ? '<div class="msg-box"><div class="msg-box-label">MSG TEXT</div><pre>' + esc(msgText) + '</pre></div>'
    : '<div class="msg-box empty"></div>';

  return '<td colspan="12"><div class="det-inner">' +
    msgBoxHtml +
    '<div class="raw-box">' +
      '<div class="raw-header">' +
        '<span class="raw-box-label">RAW JSON</span>' +
        '<button class="copy-btn" onclick="event.stopPropagation(); copyRawJson(this)">COPY JSON</button>' +
      '</div>' +
      '<pre>' + esc(JSON.stringify(rawObj, null, 2)) + '</pre>' +
    '</div>' +
    '</div></td>';
}

function buildRow(m, flash, showDate) {
  const d = m.ts ? new Date(m.ts * 1000) : null;
  const time = d
    ? (showDate
        ? d.toLocaleDateString() + ' ' + d.toLocaleTimeString()
        : d.toLocaleTimeString())
    : "—";
  const row = document.createElement("tr");
  row.className = "data-row" + (flash ? " new" : "");

  const modeKey = getModeKey(m);
  row.dataset.modeKey = modeKey;
  row.dataset.hasMsg  = m.msg ? "1" : "0";

  const srcClass = m.is_src_aircraft ? ' src-aircraft' : '';
  const dstClass = m.is_dst_aircraft ? ' dst-aircraft' : '';

  const subHtml   = m.sublabel ? '<span class="sublabel-badge">' + esc(m.sublabel) + '</span>' : '';
  const mediaHtml = (m.label === "SA") ? '<span class="media-badge" title="Media Advisory">MEDIA</span>' : '';
  const acarsRaw  = m.raw && m.raw.vdl2 && m.raw.vdl2.avlc && m.raw.vdl2.avlc.acars;
  const hasOhma   = !!(acarsRaw && acarsRaw.ohma);
  const hasMiam   = !hasOhma && ((m.label === "MA") || !!(acarsRaw && acarsRaw.miam));
  const miamHtml  = hasOhma
  ? '<span class="ohma-badge" title="OHMA (Boeing 737 MAX health monitoring)">OHMA</span>'
  : (hasMiam ? '<span class="media-badge" title="MIAM">MIAM</span>' : '');
  const reasmHtml = reasmBadge(m.reasm);
  const labelHtml = (subHtml || mediaHtml || miamHtml || reasmHtml)
    ? '<span class="label-cell"><span class="label-main">' + esc(m.label) + '</span>' + subHtml + mediaHtml + miamHtml + reasmHtml + '</span>'
    : esc(m.label);

  const srcContent = formatAddrCell(m.src, m.is_src_aircraft, m.src_gs);
  const dstContent = formatAddrCell(m.dst, m.is_dst_aircraft, m.dst_gs);
  const regContent = formatRegCell(m.reg, m.reg_db, m.ac_info);

  row.innerHTML =
    '<td class="chevron">&#9658;</td>' +
    '<td class="ts">'   + esc(time)  + '</td>' +
    '<td class="freq" style="color:' + freqColor(m.freq) + '">' + ((m.freq || 0)/1e6).toFixed(3) + '</td>' +
    '<td class="src' + srcClass + '">' + srcContent + '</td>' +
    '<td class="dst' + dstClass + '">' + dstContent + '</td>' +
    '<td>'              + esc(m.type)     + '</td>' +
    '<td>'              + modeBadge(m.mode) + '</td>' +
    '<td>'              + labelHtml       + '</td>' +
    '<td class="reg">'  + regContent      + '</td>' +
    '<td>'              + esc(m.flight)   + '</td>' +
    '<td class="sig">'  + esc(m.sig)      + '</td>' +
    '<td class="msg">'  + esc(m.msg)      + '</td>';

  const det = document.createElement("tr");
  det.className = "detail-row";
  det.dataset.modeKey = modeKey;
  det.dataset.hasMsg  = m.msg ? "1" : "0";
  det.innerHTML = buildDetailHtml(m);

  row.addEventListener("click", () => {
    const open = row.classList.toggle("open");
    det.classList.toggle("open", open);
  });

  return { row, det };
}
