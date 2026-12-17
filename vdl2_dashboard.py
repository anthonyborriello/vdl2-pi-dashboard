"""
VDL2 Monitor — Flask + SQLite + SSE
  /            live table (SSE push)
  /history     history DB with filters and pagination
  /api/search  JSON API for history page

DB structure:
  vdl2_db/YYYY-MM/YYYY-MM-DD.db
"""

from flask import Flask, Response, jsonify, request, render_template
import subprocess
import threading
import json
import queue
import sqlite3
import os
import glob
import time
import signal
import sys
import re
from functools import lru_cache
from collections import deque
from datetime import datetime
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("vdl2-monitor")

# ── PATHS, GROUND STATIONS & BASESTATION DB ───────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_ROOT  = os.path.join(BASE_DIR, "vdl2_db")
GS_FILE  = os.path.join(BASE_DIR, "VDL2_Ground_Stations.txt")
BS_DB_CANDIDATES = [
    os.path.join(BASE_DIR, "BaseStation.sqb"),
    os.path.join(BASE_DIR, "basestation.sqb"),
]

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static"),
)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

GS_MAP = {}

_bs_con  = None
_bs_cols = set()
_bs_lock = threading.Lock()


def load_gs_file():
    global GS_MAP
    mapping = {}
    if not os.path.exists(GS_FILE):
        log.info("VDL2_Ground_Stations.txt not found at %s (GS resolution disabled)", GS_FILE)
        return
    try:
        with open(GS_FILE, "r", encoding="latin-1", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith((";", "#", "/")):
                    continue
                m = re.match(r"^([0-9A-Fa-f]{6})\s+\[([^\]]+)\](?:\s+\[([^\]]+)\])?", line)
                if not m:
                    continue
                addr = m.group(1).upper()
                b1   = m.group(2).strip()
                b2   = (m.group(3) or "").strip()

                icao = ""
                m_icao = re.match(r"^([A-Z0-9]{4})\b", b1)
                if m_icao:
                    icao = m_icao.group(1)

                city = b2
                if not city:
                    city = re.sub(r"^[A-Z0-9]{4}\s+", "", b1)
                    city = re.sub(r"\s+\d+°.*", "", city).strip()

                op = "ARINC" if addr.startswith("1") else ("SITA" if addr.startswith("2") else "")
                label = f"{icao} {city}".strip() if icao else city
                mapping[addr] = {
                    "icao":  icao,
                    "city":  city,
                    "op":    op,
                    "full":  b1,
                    "label": label,
                }
        GS_MAP = mapping
        log.info("Loaded %d ground stations from VDL2_Ground_Stations.txt", len(GS_MAP))
    except Exception as exc:
        log.warning("Error reading VDL2_Ground_Stations.txt: %s", exc)


def init_bs_db():
    global _bs_con, _bs_cols
    db_path = next((p for p in BS_DB_CANDIDATES if os.path.exists(p)), None)
    if not db_path:
        log.info("BaseStation.sqb not found at %s (aircraft enrichment disabled)", BASE_DIR)
        return
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, check_same_thread=False)
        con.row_factory = sqlite3.Row
        cols = {r[1] for r in con.execute("PRAGMA table_info(Aircraft)").fetchall()}
        if "ModeS" not in cols:
            log.warning("Invalid Aircraft table in %s", db_path)
            con.close()
            return
        _bs_con  = con
        _bs_cols = cols
        cnt = con.execute("SELECT COUNT(*) FROM Aircraft").fetchone()[0]
        log.info("Loaded %s (%d aircraft)", os.path.basename(db_path), cnt)
    except Exception as exc:
        log.warning("Error opening BaseStation.sqb: %s", exc)


def _clean_bs_val(val):
    if val is None:
        return ""
    s = str(val).strip().strip("'\"").strip()
    return "" if s in ("", "-", "NULL", "None") else s


@lru_cache(maxsize=4096)
def lookup_aircraft(icao_hex):
    if not _bs_con or not icao_hex:
        return None
    hex_u = icao_hex.strip().upper()
    if len(hex_u) != 6 or hex_u == "FFFFFF":
        return None
    hex_l = hex_u.lower()
    candidates = (hex_u, hex_l, f"'{hex_u}'", f"'{hex_l}'", f'"{hex_u}"', f'"{hex_l}"')
    wanted = ["Registration", "ICAOTypeCode", "OperatorFlagCode", "RegisteredOwners", "Type", "Manufacturer"]
    sel = [c for c in wanted if c in _bs_cols]
    if not sel:
        return None
    try:
        with _bs_lock:
            row = _bs_con.execute(
                f"SELECT {', '.join(sel)} FROM Aircraft WHERE ModeS IN (?,?,?,?,?,?) LIMIT 1",
                candidates
            ).fetchone()
        if not row:
            return None
        d = {k: _clean_bs_val(row[k]) for k in sel}
        info = {
            "reg":       d.get("Registration", ""),
            "type_code": d.get("ICAOTypeCode", ""),
            "op":        d.get("OperatorFlagCode", ""),
            "owner":     d.get("RegisteredOwners", ""),
            "model":     d.get("Type", ""),
            "mfg":       d.get("Manufacturer", ""),
        }
        if not any(info.values()):
            return None
        return info
    except Exception:
        return None


def enrich_meta(m):
    out = dict(m)
    src_addr = (out.get("src") or "").upper()
    dst_addr = (out.get("dst") or "").upper()
    if not out.get("is_src_aircraft") and src_addr in GS_MAP:
        out["src_gs"] = GS_MAP[src_addr]
    if not out.get("is_dst_aircraft") and dst_addr in GS_MAP:
        out["dst_gs"] = GS_MAP[dst_addr]

    ac_hex = src_addr if out.get("is_src_aircraft") else (dst_addr if out.get("is_dst_aircraft") else "")
    if ac_hex:
        ac = lookup_aircraft(ac_hex)
        if ac:
            out["ac_info"] = ac
            if not out.get("reg") and ac.get("reg"):
                out["reg"] = ac["reg"]
                out["reg_db"] = True
    return out


load_gs_file()
init_bs_db()


# ── SQLITE STORAGE ────────────────────────────────────────────────────────────
def get_db_path(ts=None):
    dt = datetime.fromtimestamp(ts) if ts else datetime.now()
    db_dir = os.path.join(DB_ROOT, dt.strftime("%Y-%m"))
    os.makedirs(db_dir, exist_ok=True)
    return os.path.join(db_dir, dt.strftime("%Y-%m-%d.db"))


def list_db_files():
    os.makedirs(DB_ROOT, exist_ok=True)
    files = glob.glob(os.path.join(DB_ROOT, "*", "*.db"))
    files.sort(reverse=True)
    return files


def db_connect(path):
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def db_init_for_path(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = db_connect(path)

    con.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            ts              INTEGER,
            freq            INTEGER,
            src             TEXT,
            dst             TEXT,
            is_src_aircraft INTEGER DEFAULT 0,
            is_dst_aircraft INTEGER DEFAULT 0,
            type            TEXT,
            mode            TEXT,
            label           TEXT,
            sublabel        TEXT,
            reg             TEXT,
            flight          TEXT,
            msg             TEXT,
            sig             REAL,
            reasm           TEXT DEFAULT '',
            raw             TEXT,
            has_msg         INTEGER DEFAULT 0
        )
    """)

    cols = {r[1] for r in con.execute("PRAGMA table_info(messages)").fetchall()}
    if "reasm" not in cols:
        con.execute("ALTER TABLE messages ADD COLUMN reasm TEXT DEFAULT ''")

    con.execute("CREATE INDEX IF NOT EXISTS idx_ts           ON messages(ts)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_src          ON messages(src)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_dst          ON messages(dst)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_reg          ON messages(reg)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_mode         ON messages(mode)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_freq         ON messages(freq)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_src_aircraft ON messages(is_src_aircraft)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_dst_aircraft ON messages(is_dst_aircraft)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_has_msg      ON messages(has_msg)")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.commit()
    con.close()


db_init_for_path(get_db_path())

db_lock = threading.Lock()
_write_con      = None
_write_con_path = None
_insert_count   = 0
_last_commit_ts = time.time()
_COMMIT_EVERY   = 20
_COMMIT_SECS    = 3.0
_initialized_paths: set = set()


def _get_write_con(path):
    global _write_con, _write_con_path
    if _write_con is None or _write_con_path != path:
        if _write_con is not None:
            try:
                _write_con.commit()
                _write_con.close()
            except Exception:
                pass
        _write_con = db_connect(path)
        _write_con.execute("PRAGMA journal_mode=WAL")
        _write_con.execute("PRAGMA synchronous=NORMAL")
        _write_con_path = path
    return _write_con


def db_insert(m):
    global _insert_count, _last_commit_ts
    with db_lock:
        path = get_db_path(m.get("ts"))
        if path not in _initialized_paths:
            db_init_for_path(path)
            _initialized_paths.add(path)

        con = _get_write_con(path)
        con.execute("""
            INSERT INTO messages
            (ts,freq,src,dst,is_src_aircraft,is_dst_aircraft,type,mode,label,sublabel,reg,flight,msg,sig,reasm,raw,has_msg)
            VALUES
            (:ts,:freq,:src,:dst,:is_src_aircraft,:is_dst_aircraft,:type,:mode,:label,:sublabel,:reg,:flight,:msg,:sig,:reasm,:raw,:has_msg)
        """, {**m, "raw": json.dumps(m["raw"], ensure_ascii=False), "has_msg": 1 if m.get("msg") else 0})

        _insert_count += 1
        now = time.time()
        if _insert_count >= _COMMIT_EVERY or (now - _last_commit_ts) >= _COMMIT_SECS:
            con.commit()
            _insert_count = 0
            _last_commit_ts = now


def _db_flusher():
    global _insert_count, _last_commit_ts
    while True:
        time.sleep(2)
        with db_lock:
            if _write_con is not None and _insert_count > 0 and (time.time() - _last_commit_ts) >= _COMMIT_SECS:
                try:
                    _write_con.commit()
                    _insert_count = 0
                    _last_commit_ts = time.time()
                except Exception:
                    pass


def build_where_and_params(src="", dst="", reg="", flight="", text="", mode="", freq="",
                           date_from="", date_to="", direction="", has_msg=False):
    where = []
    params = []

    if src:
        where.append("src LIKE ?")
        params.append(f"%{src}%")
    if dst:
        where.append("dst LIKE ?")
        params.append(f"%{dst}%")
    if reg:
        where.append("reg LIKE ?")
        params.append(f"%{reg}%")
    if flight:
        where.append("flight LIKE ?")
        params.append(f"%{flight}%")
    if text:
        where.append("msg LIKE ?")
        params.append(f"%{text}%")
    if mode:
        where.append("mode = ?")
        params.append(mode)
    if freq:
        where.append("freq = ?")
        params.append(int(freq))

    if direction == "aa":
        where.extend(["is_src_aircraft = 1", "is_dst_aircraft = 1"])
    elif direction == "ag":
        where.extend(["is_src_aircraft = 1", "is_dst_aircraft = 0"])
    elif direction == "ga":
        where.extend(["is_src_aircraft = 0", "is_dst_aircraft = 1"])
    elif direction == "gg":
        where.extend(["is_src_aircraft = 0", "is_dst_aircraft = 0"])

    if date_from:
        where.append("ts >= ?")
        params.append(int(datetime.strptime(date_from, "%Y-%m-%d").timestamp()))
    if date_to:
        where.append("ts <= ?")
        params.append(int(datetime.strptime(date_to, "%Y-%m-%d").timestamp()) + 86399)
    if has_msg:
        where.append("has_msg = 1")

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    return where_sql, params


def _db_files_for_range(date_from="", date_to=""):
    all_files = list_db_files()
    if not date_from and not date_to:
        return all_files
    result = []
    for path in all_files:
        day_str = os.path.basename(path).replace(".db", "")
        if date_from and day_str < date_from:
            continue
        if date_to and day_str > date_to:
            continue
        result.append(path)
    return result


def db_search_all(src="", dst="", reg="", flight="", text="", mode="", freq="",
                  date_from="", date_to="", order="DESC", page=1, per_page=100,
                  direction="", has_msg=False):
    where_sql, params = build_where_and_params(
        src=src, dst=dst, reg=reg, flight=flight, text=text, mode=mode, freq=freq,
        date_from=date_from, date_to=date_to, direction=direction, has_msg=has_msg
    )

    db_files = _db_files_for_range(date_from, date_to)
    order_sql = "DESC" if order == "DESC" else "ASC"

    file_counts = []
    db_total    = 0

    for path in db_files:
        try:
            con = db_connect(path)
            db_total += con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            n = con.execute(f"SELECT COUNT(*) FROM messages {where_sql}", params).fetchone()[0]
            con.close()
            if n > 0:
                file_counts.append((path, n))
        except Exception:
            pass

    total = sum(n for _, n in file_counts)
    if total == 0:
        return {"total": 0, "db_total": db_total, "rows": []}

    if order_sql == "ASC":
        file_counts = list(reversed(file_counts))

    offset_needed = (page - 1) * per_page
    rows = []

    for path, count in file_counts:
        if offset_needed >= count:
            offset_needed -= count
            continue

        still_needed = per_page - len(rows)
        try:
            con = db_connect(path)
            rows_raw = con.execute(
                f"SELECT * FROM messages {where_sql} ORDER BY ts {order_sql} LIMIT ? OFFSET ?",
                params + [still_needed, offset_needed]
            ).fetchall()
            con.close()

            for r in rows_raw:
                d = dict(r)
                try:
                    d["raw"] = json.loads(d["raw"])
                except Exception:
                    pass
                rows.append(enrich_meta(d))

            offset_needed = 0
        except Exception:
            pass

        if len(rows) >= per_page:
            break

    return {"total": total, "db_total": db_total, "rows": rows}


# ── RAM BUFFER (live) ─────────────────────────────────────────────────────────
RAM_SIZE = 300
ram_buf = deque(maxlen=RAM_SIZE)
subscribers = []
subs_lock = threading.Lock()

# ── EXTRACT HELPERS ───────────────────────────────────────────────────────────
_SKIP_CPDLC_KEYS = {
    "err", "crc_ok", "msg_type", "asn1_type", "present",
    "msg_id", "msg_ref", "logical_ack", "time_stamp", "timestamp",
    "header", "atc_msg_header", "choice", "choice_label", "elem_label",
}


def _collect_data_values(obj, vals, depth=0):
    if depth > 6 or len(vals) > 12:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _SKIP_CPDLC_KEYS:
                continue
            if isinstance(v, (dict, list)):
                if isinstance(v, dict) and not v:
                    continue
                _collect_data_values(v, vals, depth + 1)
            elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
                s = str(v).strip()
                if s:
                    vals.append(s)
    elif isinstance(obj, list):
        for item in obj:
            _collect_data_values(item, vals, depth + 1)


def _summarize_cpdlc(cpdlc_obj):
    if not isinstance(cpdlc_obj, dict) or not cpdlc_obj:
        return ""

    ul_keys = ("atc_uplink_message", "atc_uplink_msg", "cpdlc_ul_msg", "ul_msg", "protected_ground_pdus")
    dl_keys = ("atc_downlink_message", "atc_downlink_msg", "cpdlc_dl_msg", "dl_msg", "protected_aircraft_pdus")

    prefix = ""
    msg_root = cpdlc_obj
    for k in ul_keys:
        if isinstance(cpdlc_obj.get(k), dict):
            prefix = "[UL] "
            msg_root = cpdlc_obj[k]
            break
    if not prefix:
        for k in dl_keys:
            if isinstance(cpdlc_obj.get(k), dict):
                prefix = "[DL] "
                msg_root = cpdlc_obj[k]
                break

    if isinstance(msg_root.get("data"), dict):
        for inner_k in ("atc_uplink_message", "atc_downlink_message", "atc_uplink_msg", "atc_downlink_msg"):
            if isinstance(msg_root["data"].get(inner_k), dict):
                msg_root = msg_root["data"][inner_k]
                break

    hdr = msg_root.get("header") or msg_root.get("atc_msg_header") or {}
    hdr_str = ""
    if isinstance(hdr, dict):
        mid  = hdr.get("msg_id")
        mref = hdr.get("msg_ref")
        if mid is not None and mref is not None:
            hdr_str = f"#{mid}->{mref} "
        elif mid is not None:
            hdr_str = f"#{mid} "

    parts = []
    elements = (msg_root.get("msg_data") or {}).get("msg_elements")
    if isinstance(elements, list):
        for item in elements:
            if not isinstance(item, dict):
                continue
            el = item.get("msg_element") if isinstance(item.get("msg_element"), dict) else item
            label = (el.get("choice_label") or el.get("elem_label") or el.get("choice") or "").strip()
            vals = []
            if "data" in el:
                _collect_data_values(el["data"], vals)
            else:
                _collect_data_values(el, vals)
            if label and vals:
                parts.append(f"{label}: {' '.join(vals)}")
            elif label:
                parts.append(label)
            elif vals:
                parts.append(" ".join(vals))

    if not parts and isinstance(msg_root.get("choice"), str):
        ch = re.sub(r"([a-z])([A-Z])", r"\1 \2", msg_root["choice"]).upper()
        vals = []
        _collect_data_values(msg_root.get("data"), vals)
        parts.append(f"{ch}: {' '.join(vals)}" if vals else ch)

    if not parts:
        vals = []
        _collect_data_values(msg_root, vals)
        body = " | ".join(vals) if vals else "CPDLC"
    else:
        body = " | ".join(parts)

    out = f"{prefix}{hdr_str}{body}".strip()
    return out[:240] + ("…" if len(out) > 240 else "")


def _summarize_cm(cm_obj):
    if not isinstance(cm_obj, dict) or not cm_obj:
        return "", ""

    prefix = ""
    root = cm_obj
    if isinstance(cm_obj.get("cm_aircraft_message"), dict):
        prefix = "[CM DL] "
        root = cm_obj["cm_aircraft_message"]
    elif isinstance(cm_obj.get("cm_ground_message"), dict):
        prefix = "[CM UL] "
        root = cm_obj["cm_ground_message"]

    choice = root.get("choice") or ""
    data   = root.get("data") or {}
    inner  = {}
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, dict):
                inner = v
                break
        if not inner:
            inner = data

    flight_id = (inner.get("flight_id") or "").strip() if isinstance(inner, dict) else ""
    dep = (inner.get("departure_airport") or "").strip() if isinstance(inner, dict) else ""
    dst = (inner.get("destination_airport") or "").strip() if isinstance(inner, dict) else ""
    fac = (inner.get("facility_designation") or "").strip() if isinstance(inner, dict) else ""

    action = choice[2:] if choice.lower().startswith("cm") else choice
    action = re.sub(r"([a-z])([A-Z])", r"\1 \2", action or "CM").strip().upper()

    parts = [action]
    if flight_id:
        parts.append(flight_id)
    if dep or dst:
        parts.append(f"{dep or '?'}->{dst or '?'}")
    if fac:
        parts.append(f"FAC={fac}")

    if len(parts) == 1 and isinstance(inner, dict):
        extra = [f"{k}={v}" for k, v in inner.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
        if extra:
            parts.append(" ".join(extra[:3]))

    return (prefix + " ".join(parts)).strip(), flight_id



def _summarize_xid(xid_obj):
    if not isinstance(xid_obj, dict) or xid_obj.get("err"):
        return ""

    xtype = (xid_obj.get("type") or "").upper()
    descr = (xid_obj.get("type_descr") or "").lower()
    if xtype == "GSIF":
        tag = "[GSIF]"
    elif xtype == "XID_CMD_HO":
        tag = "[HO REQ]" if ("request" in descr or "broadcast" in descr) else "[HO]"
    elif xtype == "XID_RSP_HO":
        tag = "[HO RSP]"
    elif xtype == "XID_CMD_LE":
        tag = "[LE]"
    elif xtype == "XID_RSP_LE":
        tag = "[LE RSP]"
    else:
        tag = f"[XID {xtype}]" if xtype else "[XID]"

    params = {
        vp["name"]: vp.get("value")
        for vp in (xid_obj.get("vdl_params") or [])
        if isinstance(vp, dict) and vp.get("name")
    }

    parts = []
    if params.get("dst_airport"):
        parts.append(f"DST {params['dst_airport']}")
    if params.get("airport_coverage"):
        parts.append(f"COV {params['airport_coverage']}")

    ac_loc = params.get("ac_location")
    if isinstance(ac_loc, dict):
        loc = ac_loc.get("loc") or {}
        lat, lon = loc.get("lat"), loc.get("lon")
        alt = ac_loc.get("alt")
        if (lat or lon) and lat is not None and lon is not None:
            s = f"POS {lat:.2f},{lon:.2f}"
            if alt:
                s += f" alt={alt}"
            parts.append(s)
        elif alt:
            parts.append(f"alt={alt}")

    auto = params.get("autotune_freq")
    if isinstance(auto, dict) and auto.get("freq_mhz"):
        freq_s = f"-> {auto['freq_mhz']:.3f} MHz"
        rgs = params.get("replacement_ground_stations") or []
        if isinstance(rgs, list) and rgs:
            gs_list = []
            for g in rgs[:2]:
                g_u = str(g).upper()
                icao = (GS_MAP.get(g_u) or {}).get("icao")
                gs_list.append(f"{g_u} {icao}" if icao else g_u)
            freq_s += f" ({', '.join(gs_list)})"
        parts.append(freq_s)

    alt_gs = params.get("alternate_ground_stations")
    if not auto and isinstance(alt_gs, list) and alt_gs:
        shown = [str(g).upper() for g in alt_gs[:3]]
        extra = f" (+{len(alt_gs) - 3})" if len(alt_gs) > 3 else ""
        parts.append("ALT_GS " + ",".join(shown) + extra)

    if xtype == "GSIF":
        mask = params.get("system_mask") or []
        if "F00000" in mask:
            parts.append("ARINC")
        elif "200000" in mask:
            parts.append("SITA")
        gs_loc = params.get("gs_location")
        if isinstance(gs_loc, dict) and gs_loc.get("lat") is not None and gs_loc.get("lon") is not None:
            parts.append(f"{gs_loc['lat']:.2f},{gs_loc['lon']:.2f}")

    return f"{tag} " + " | ".join(parts) if parts else tag


def _dms_to_dec(coord):
    if not isinstance(coord, dict) or coord.get("deg") is None:
        return None
    val = float(coord["deg"]) + float(coord.get("min", 0)) / 60.0 + float(coord.get("sec", 0)) / 3600.0
    if (coord.get("dir") or "").lower() in ("south", "west", "s", "w"):
        val = -val
    return val


def _summarize_adsc(adsc_obj):
    if not isinstance(adsc_obj, dict) or not adsc_obj:
        return ""

    # ATN-B2 ADS-C (adsc_v2)
    rep = adsc_obj.get("adsc_report")
    if isinstance(rep, dict):
        choice = rep.get("choice") or ""
        data   = rep.get("data") or {}
        rdata  = None
        if isinstance(data, dict):
            if isinstance(data.get("report_data"), dict):
                rdata = data["report_data"]
            else:
                for v in data.values():
                    if isinstance(v, dict) and isinstance(v.get("report_data"), dict):
                        rdata = v["report_data"]
                        break

        if isinstance(rdata, dict):
            parts = []
            pos = rdata.get("position") or {}
            lat, lon = _dms_to_dec(pos.get("lat")), _dms_to_dec(pos.get("lon"))
            alt = (pos.get("alt") or {}).get("val")
            p_str = []
            if lat is not None and lon is not None:
                p_str.append(f"{lat:.3f},{lon:.3f}")
            if alt is not None:
                p_str.append(f"alt={alt}")
            if p_str:
                parts.append("POS " + " ".join(p_str))

            gv = rdata.get("ground_vector") or {}
            av = rdata.get("air_vector") or {}
            spd  = (gv.get("ground_speed") or {}).get("val")
            trk  = (gv.get("ground_track") or {}).get("val")
            vspd = (gv.get("vertical_rate") or {}).get("val")
            mach = ((((av.get("airspeed") or {}).get("data") or {}).get("mach_and_ias") or {}).get("mach") or {}).get("val")
            vp = []
            if spd is not None:
                vp.append(f"GS={spd}kt")
            if trk is not None:
                vp.append(f"TRK={round(trk)}°")
            if mach is not None:
                vp.append(f"M{mach}")
            if vspd is not None and abs(vspd) >= 100:
                vp.append(f"VS={vspd:+d}fpm" if isinstance(vspd, int) else f"VS={vspd}fpm")
            if vp:
                parts.append(" ".join(vp))

            met = rdata.get("meteo_data") or {}
            wdir = (met.get("wind_direction") or {}).get("val")
            wspd = ((((met.get("wind_speed") or {}).get("data") or {}).get("wind_speed")) or {}).get("val")
            temp = (met.get("temperature") or {}).get("val")
            mp = []
            if wdir is not None and wspd is not None:
                mp.append(f"WIND {int(round(wdir)):03d}°/{wspd}kt")
            if temp is not None:
                mp.append(f"{temp}°C")
            if mp:
                parts.append(" ".join(mp))

            epp = rdata.get("extended_projected_profile") or {}
            epp_wpts = [
                (w.get("waypoint_data") or {}).get("waypoint_name")
                for w in (epp.get("extended_waypoint_sequence") or [])
                if isinstance(w, dict) and (w.get("waypoint_data") or {}).get("waypoint_name")
            ]
            mass = (epp.get("gross_mass") or {}).get("val")
            if epp_wpts:
                route_s = f"{epp_wpts[0]}..{epp_wpts[-1]}" if len(epp_wpts) > 1 else epp_wpts[0]
                if mass is not None:
                    route_s += f" ({mass/1000:.1f}t)"
                parts.append("EPP " + route_s)
            elif mass is not None:
                parts.append(f"MASS {mass/1000:.1f}t")

            return "[ADS-C v2] " + (" | ".join(parts) if parts else (choice or "REPORT"))

        return "[ADS-C v2] " + (choice.replace("-", " ").upper() if choice else "MSG")

    # FANS-1/A ADS-C
    parts = []
    tags = adsc_obj.get("tags")
    if isinstance(tags, list):
        for t in tags:
            if not isinstance(t, dict):
                continue
            if "basic_report" in t and isinstance(t["basic_report"], dict):
                br = t["basic_report"]
                lat, lon, alt = br.get("lat"), br.get("lon"), br.get("alt")
                pos = []
                if lat is not None and lon is not None:
                    pos.append(f"{lat:.3f},{lon:.3f}" if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) else f"{lat},{lon}")
                if alt is not None:
                    pos.append(f"alt={alt}")
                if pos:
                    parts.append("POS " + " ".join(pos))
            elif "earth_ref_data" in t and isinstance(t["earth_ref_data"], dict):
                er = t["earth_ref_data"]
                spd  = er.get("gnd_spd_kts") or er.get("gnd_spd")
                trk  = er.get("true_trk_deg") if er.get("true_trk_deg") is not None else er.get("true_track")
                vspd = er.get("vspd_ftmin")
                ep = []
                if spd is not None:
                    ep.append(f"GS={spd}kt")
                if trk is not None:
                    ep.append(f"TRK={round(trk)}°" if isinstance(trk, (int, float)) else f"TRK={trk}")
                if vspd is not None:
                    ep.append(f"VS={vspd:+d}fpm" if isinstance(vspd, int) else f"VS={vspd}fpm")
                if ep:
                    parts.append(" ".join(ep))
            elif "predicted_route" in t and isinstance(t["predicted_route"], dict):
                pr = t["predicted_route"]
                wpts = []
                for wk in ("next_wpt", "next_next_wpt"):
                    w = pr.get(wk)
                    if isinstance(w, dict) and w.get("lat") is not None and w.get("lon") is not None:
                        s = f"{w['lat']:.3f},{w['lon']:.3f}"
                        if w.get("alt") is not None:
                            s += f"@{w['alt']}"
                        if w.get("eta_sec") is not None:
                            s += f"({w['eta_sec']}s)"
                        wpts.append(s)
                if wpts:
                    parts.append("NEXT " + " -> ".join(wpts))
                else:
                    parts.append("PREDICTED ROUTE")
            elif "meteo_data" in t and isinstance(t["meteo_data"], dict):
                md = t["meteo_data"]
                wdir = md.get("wind_dir_true_deg")
                wspd = md.get("wind_spd_kts")
                temp = md.get("temp_c")
                mp = []
                if wdir is not None and wspd is not None:
                    mp.append(f"WIND {int(round(wdir)):03d}°/{wspd}kt")
                elif wspd is not None:
                    mp.append(f"WIND {wspd}kt")
                if temp is not None:
                    mp.append(f"{temp}°C")
                parts.append(" ".join(mp) if mp else "METEO DATA")
            else:
                for k in t.keys():
                    if k != "err":
                        parts.append(k.replace("_", " ").upper())

    if not parts:
        lat, lon, alt = adsc_obj.get("lat"), adsc_obj.get("lon"), adsc_obj.get("alt")
        if lat is not None and lon is not None:
            parts.append(f"POS {lat},{lon}")
        if alt is not None:
            parts.append(f"alt={alt}")
        if not parts:
            keys = [k for k in adsc_obj.keys() if k not in ("err", "crc_ok")]
            parts.append(" ".join(keys[:4]) if keys else "ADS-C")

    return "[ADS-C] " + " | ".join(parts)


def _summarize_media_adv(ma_obj, raw_text=""):
    if not isinstance(ma_obj, dict) or ma_obj.get("err"):
        return raw_text

    cur = ma_obj.get("current_link") or {}
    descr = cur.get("descr") or cur.get("code") or "?"
    code  = cur.get("code") or ""
    link_str = f"{descr} ({code})" if (code and descr != code) else descr
    state = "ESTABLISHED" if cur.get("established") else "LOST"

    t = cur.get("time") or {}
    t_str = f" @ {t['hour']:02d}:{t['min']:02d}:{t['sec']:02d}Z" if all(k in t for k in ("hour", "min", "sec")) else ""

    avail_list = [
        (item.get("descr") or item.get("code") or "")
        for item in (ma_obj.get("links_avail") or [])
        if isinstance(item, dict)
    ]
    avail_list = [a for a in avail_list if a]
    avail_str = f" | avail: {', '.join(avail_list)}" if avail_list else ""
    raw_suffix = f" [{raw_text}]" if raw_text else ""
    return f"[MEDIA] {link_str} {state}{t_str}{avail_str}{raw_suffix}"


def _find_miam_core(obj):
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("miam_core"), dict):
        return obj["miam_core"]
    for v in obj.values():
        if isinstance(v, dict):
            res = _find_miam_core(v)
            if res is not None:
                return res
    return None


def _find_reasm_recursive(obj):
    if not isinstance(obj, dict):
        return []
    found = []
    for k in ("reasm_status", "reassembly"):
        v = obj.get(k)
        if isinstance(v, str) and v:
            found.append(v)
    for v in obj.values():
        if isinstance(v, dict):
            found.extend(_find_reasm_recursive(v))
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    found.extend(_find_reasm_recursive(item))
    return found


def _extract_msg_field(container):
    if not isinstance(container, dict):
        return ""
    msg_obj = container.get("message")
    if isinstance(msg_obj, dict):
        if isinstance(msg_obj.get("text"), str):
            return msg_obj["text"]
        if msg_obj.get("json") is not None:
            return json.dumps(msg_obj["json"], ensure_ascii=False)
        if isinstance(msg_obj.get("xml"), str):
            return msg_obj["xml"]
    elif isinstance(msg_obj, str):
        return msg_obj

    for k in ("text", "msg_text", "xml"):
        if isinstance(container.get(k), str) and container[k]:
            return container[k]
    if container.get("json") is not None:
        return json.dumps(container["json"], ensure_ascii=False)
    return ""


def _summarize_miam_or_ohma(acars):
    miam = acars.get("miam")
    ohma = acars.get("ohma")
    inner_label = ""
    inner_sub   = ""
    decoded_text = ""

    if isinstance(miam, dict):
        core = _find_miam_core(miam)
        if isinstance(core, dict):
            data = core.get("data") or {}
            inner_acars = data.get("acars") if isinstance(data.get("acars"), dict) else {}
            non_acars   = data.get("non_acars") if isinstance(data.get("non_acars"), dict) else {}

            if inner_acars:
                inner_label  = inner_acars.get("label") or ""
                inner_sub    = inner_acars.get("sublabel") or ""
                decoded_text = _extract_msg_field(inner_acars)

            if not decoded_text and non_acars:
                txt = _extract_msg_field(non_acars)
                app_id = non_acars.get("app_id") or ""
                if txt:
                    decoded_text = f"[{app_id}] {txt}" if app_id else txt

            if not decoded_text:
                decoded_text = _extract_msg_field(data)

            arinc = inner_acars.get("arinc622") or data.get("arinc622")
            if isinstance(arinc, dict):
                if arinc.get("cpdlc"):
                    decoded_text = _summarize_cpdlc(arinc["cpdlc"]) or decoded_text
                elif arinc.get("adsc"):
                    decoded_text = _summarize_adsc(arinc["adsc"]) or decoded_text

    if not decoded_text and isinstance(ohma, dict):
        decoded_text = _extract_msg_field(ohma)

    return decoded_text, inner_label, inner_sub


# ── EXTRACT ───────────────────────────────────────────────────────────────────
def extract(msg):
    v     = msg.get("vdl2", {})
    avlc  = v.get("avlc", {})
    src   = avlc.get("src", {})
    dst   = avlc.get("dst", {})
    acars = avlc.get("acars", {})
    x25   = avlc.get("x25", {})
    clnp  = x25.get("clnp", {})
    cotp  = clnp.get("cotp", {})
    acse  = cotp.get("acse", {})
    x225  = cotp.get("x225_spdu", {}) if isinstance(cotp.get("x225_spdu"), dict) else {}
    x227  = cotp.get("x227_apdu") or x225.get("x227_apdu") or {}
    if not isinstance(x227, dict):
        x227 = {}

    atn_cpdlc = cotp.get("cpdlc") or x227.get("cpdlc") or acse.get("cpdlc") or {}
    atn_adsc  = cotp.get("adsc_v2") or cotp.get("adsc") or x227.get("adsc_v2") or x227.get("adsc") or acse.get("adsc_v2") or acse.get("adsc") or {}
    atn_cm    = cotp.get("context_mgmt") or x227.get("context_mgmt") or {}

    arinc622   = acars.get("arinc622", {}) if isinstance(acars, dict) else {}
    fans_cpdlc = arinc622.get("cpdlc", {}) if isinstance(arinc622, dict) else {}
    fans_adsc  = arinc622.get("adsc", {})  if isinstance(arinc622, dict) else {}
    media_adv  = acars.get("media-adv", {}) if isinstance(acars, dict) else {}
    miam       = acars.get("miam", {}) if isinstance(acars, dict) else {}
    ohma       = acars.get("ohma", {}) if isinstance(acars, dict) else {}
    xid        = avlc.get("xid", {}) if isinstance(avlc, dict) else {}

    is_src_ac = 1 if src.get("type") == "Aircraft" else 0
    is_dst_ac = 1 if dst.get("type") == "Aircraft" else 0

    reg = (acars.get("reg") or arinc622.get("air_addr") or "")
    if reg.startswith("."):
        reg = reg[1:]

    if not reg:
        ac_hex = src.get("addr", "") if is_src_ac else (dst.get("addr", "") if is_dst_ac else "")
        ac_info = lookup_aircraft(ac_hex)
        if ac_info and ac_info.get("reg"):
            reg = ac_info["reg"]

    sublabel = acars.get("sublabel", "") or ""
    flight   = acars.get("flight", "") or ""

    if atn_cpdlc or fans_cpdlc:
        mode = "CPDLC"
    elif atn_adsc or fans_adsc:
        mode = "ADSC"
    elif atn_cm:
        mode = "CM"
    elif acars:
        mode = "ACARS"
    elif x25:
        mode = "X25"
    elif xid:
        mode = "XID"
    else:
        mode = ""

    msg_text = acars.get("msg_text", "") or ""
    if fans_cpdlc:
        summary = _summarize_cpdlc(fans_cpdlc)
        msg_text = summary or msg_text
    elif fans_adsc:
        summary = _summarize_adsc(fans_adsc)
        msg_text = summary or msg_text
    elif media_adv:
        msg_text = _summarize_media_adv(media_adv, msg_text)
    elif miam or ohma:
        decoded_text, inner_label, inner_sub = _summarize_miam_or_ohma(acars)
        if decoded_text:
            msg_text = decoded_text
        if not sublabel:
            if inner_label and inner_sub:
                sublabel = f"{inner_label}/{inner_sub}"
            elif inner_sub or inner_label:
                sublabel = inner_sub or inner_label
    elif atn_cpdlc and not msg_text:
        msg_text = _summarize_cpdlc(atn_cpdlc)
    elif atn_adsc and not msg_text:
        msg_text = _summarize_adsc(atn_adsc)
    elif atn_cm and not msg_text:
        cm_msg, cm_flight = _summarize_cm(atn_cm)
        msg_text = cm_msg
        if not flight and cm_flight:
            flight = cm_flight
    elif xid and not msg_text:
        msg_text = _summarize_xid(xid)

    reasm_list = []
    if isinstance(acars, dict):
        reasm_list.extend(_find_reasm_recursive(acars))
    if isinstance(x25, dict):
        reasm_list.extend(_find_reasm_recursive(x25))
    reasm = next((r for r in reasm_list if r != "skipped"), reasm_list[0] if reasm_list else "")

    return {
        "ts":       v.get("t", {}).get("sec"),
        "freq":     v.get("freq", 0),
        "src":      src.get("addr", ""),
        "dst":      dst.get("addr", ""),
        "is_src_aircraft": is_src_ac,
        "is_dst_aircraft": is_dst_ac,
        "type":     avlc.get("frame_type", ""),
        "mode":     mode,
        "label":    acars.get("label", ""),
        "sublabel": sublabel,
        "reg":      reg,
        "flight":   flight,
        "msg":      msg_text,
        "sig":      round(v.get("sig_level", 0), 1),
        "reasm":    reasm,
        "raw":      msg,
    }



# ── BROADCAST & READER ────────────────────────────────────────────────────────
def broadcast(m):
    payload = json.dumps(enrich_meta(m), ensure_ascii=False)
    dead = []
    with subs_lock:
        for q in subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                dead.append(q)
        for q in dead:
            if q in subscribers:
                subscribers.remove(q)


def _pipe_stderr(proc):
    for line in proc.stderr:
        line = line.strip()
        if line:
            log.info("[dumpvdl2] %s", line)


def reader():
    cmd = [
        "/usr/local/bin/dumpvdl2",
        "--rtlsdr", "0",
        "--output", "decoded:json:file:path=-",
        "136725000",
        "136775000",
        "136825000",
        "136875000",
        "136975000",
    ]
    while True:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1
        )
        threading.Thread(target=_pipe_stderr, args=(proc,), daemon=True).start()

        for line in proc.stdout:
            try:
                line = line.strip()
                if not line:
                    continue
                j = json.loads(line)
                m = extract(j)
                ram_buf.appendleft(m)
                db_insert(m)
                broadcast(m)
            except Exception as exc:
                log.warning("Parse/insert error: %s", exc)

        rc = proc.wait()
        log.warning("dumpvdl2 exited (code=%s), restarting in 3s...", rc)
        time.sleep(3)


def _shutdown_handler(signum, frame):
    global _write_con
    with db_lock:
        if _write_con is not None:
            try:
                _write_con.commit()
                _write_con.close()
            except Exception:
                pass
    if _bs_con is not None:
        try:
            _bs_con.close()
        except Exception:
            pass
    sys.exit(0)


signal.signal(signal.SIGTERM, _shutdown_handler)
signal.signal(signal.SIGINT,  _shutdown_handler)

threading.Thread(target=_db_flusher, daemon=True).start()
threading.Thread(target=reader, daemon=True).start()


# ── ROUTES ────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("live.html")


@app.route("/history")
def history_page():
    return render_template("history.html")


@app.route("/api/ram")
def api_ram():
    return jsonify([enrich_meta(m) for m in ram_buf])


@app.route("/api/search")
def api_search():
    src       = request.args.get("src", "").strip()
    dst       = request.args.get("dst", "").strip()
    reg       = request.args.get("reg", "").strip()
    flight    = request.args.get("flight", "").strip()
    text      = request.args.get("text", "").strip()
    mode      = request.args.get("mode", "").strip()
    freq      = request.args.get("freq", "").strip()
    direction = request.args.get("dir", "").strip()
    date_from = request.args.get("from", "").strip()
    date_to   = request.args.get("to", "").strip()
    order     = "DESC" if request.args.get("order", "desc") == "desc" else "ASC"
    page      = max(1, int(request.args.get("page", 1)))
    per_page  = min(500, max(1, int(request.args.get("per_page", 100))))
    has_msg   = request.args.get("has_msg", "").strip() == "1"

    return jsonify(db_search_all(
        src=src, dst=dst, reg=reg, flight=flight, text=text,
        mode=mode, freq=freq,
        date_from=date_from, date_to=date_to,
        order=order, page=page, per_page=per_page,
        direction=direction, has_msg=has_msg
    ))


@app.route("/stream")
def stream():
    q = queue.Queue(maxsize=200)
    with subs_lock:
        subscribers.append(q)

    def generate():
        try:
            while True:
                try:
                    payload = q.get(timeout=15)
                    yield f"data: {payload}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            with subs_lock:
                if q in subscribers:
                    subscribers.remove(q)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
