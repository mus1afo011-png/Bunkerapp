import os
import json
import time
import random
import html
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify, render_template_string
import telebot
from telebot import types

# ==========================================
# KONFIGURATSIYA
# ==========================================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
GENERAL_ADMIN_ID = int(os.environ.get("GENERAL_ADMIN_ID", "0") or 0)
PORT = int(os.environ.get("PORT", 10000))

RAW_URL = (
    os.environ.get("WEBAPP_URL")
    or os.environ.get("RENDER_EXTERNAL_URL")
    or ""
).strip().rstrip("/")

if RAW_URL and not RAW_URL.startswith("http"):
    RAW_URL = "https://" + RAW_URL

UZ_TZ = timezone(timedelta(hours=5))

def now_uz():
    return datetime.now(UZ_TZ)

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
app = Flask(__name__)

# ==========================================
# MA'LUMOTLAR BAZASI
# ==========================================
DATA_FILE = "bunker_miniapp_data.json"
LOCK = threading.RLock()

DEFAULT_SETTINGS = {
    "min_players": 2,
    "turn_seconds": 45,
    "vote_seconds": 45,
    "defense_seconds": 25,
    "daily_bonus": 5,
    "win_coins": 50,
    "antimat": True,
    "mute_minutes": 2,
    "autoban_hours": 1
}

STATE = {
    "users": {},
    "rooms": {},
    "settings": dict(DEFAULT_SETTINGS),
    "bonus_requests": []
}

BAD_WORDS = ["jalab", "sik", "qo'toq", "qotoq", "aming", "gandon", "pidr", "blya", "suka", "nahuy", "dalbayob"]

SCENARIOS = [
    {"title": "Yadroviy qish", "bunker": "Yer osti harbiy bunkeri. 1 yillik oziq-ovqat, suv filtri buzilgan."},
    {"title": "Zombi pandemiyasi", "bunker": "Sobiq laboratoriya bunkeri. Elektr generatori bor, dori-darmon kam."},
    {"title": "Asteroid zarbasi", "bunker": "Tog' ichidagi maxfiy boshpana. Issiqlik tizimi soz, tibbiy xona jihozlangan."}
]

CARDS_POOL = {
    "Kasb": ["Jarroh", "Muhandis", "Oshpaz", "Dasturchi", "Fermer", "Harbiy", "O'qituvchi", "Sartarosh", "Mexanik", "Psixolog"],
    "Sog'liq": ["Mutlaqo sog'lom", "Astma (yengil)", "Ko'zi xira (-3)", "Sog'lom (sportchi)", "Allergiya (changga)", "Yuragi zaif"],
    "Yosh / Jins": ["Erkak, 26 yosh", "Ayol, 24 yosh", "Erkak, 42 yosh", "Ayol, 35 yosh", "Erkak, 19 yosh", "Ayol, 51 yosh"],
    "Buyum": ["Dorixona qutisi", "Ko'p funksiyali pichoq", "Suv tozalagich", "Ratsiya", "Urug'lar to'plami", "Fonar va batareya"],
    "Xobbi": ["Ovchilik", "Pazandachilik", "Birinchi yordam", "Shaxmat", "Bog'dorchilik", "G'iybat qilish"],
    "Fobiya": ["Fobiyasi yo'q", "Klostrofobiya (tor joy)", "Qorong'ulikdan qo'rqish", "Qondan qo'rqish", "Balandlikdan qo'rqish"]
}

def save_state():
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "users": STATE["users"],
                    "settings": STATE["settings"],
                    "bonus_requests": STATE["bonus_requests"]
                },
                f,
                ensure_ascii=False,
                indent=2
            )
    except Exception:
        pass

def load_state():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                STATE["users"] = loaded.get("users", {})
                STATE["settings"] = {**DEFAULT_SETTINGS, **loaded.get("settings", {})}
                STATE["bonus_requests"] = loaded.get("bonus_requests", [])
        except Exception:
            pass

load_state()

def is_general(uid):
    return GENERAL_ADMIN_ID != 0 and int(uid) == GENERAL_ADMIN_ID

def get_user(uid, name="O'yinchi", username=""):
    suid = str(uid)
    with LOCK:
        if suid not in STATE["users"]:
            STATE["users"][suid] = {
                "id": int(uid),
                "name": name or f"O'yinchi {uid}",
                "username": username or "",
                "coins": 20,
                "wins": 0,
                "games": 0,
                "last_bonus": "",
                "warns": 0,
                "short_bans": 0,
                "ban_until": 0
            }
            save_state()
        else:
            if name and name != "O'yinchi":
                STATE["users"][suid]["name"] = name
            if username:
                STATE["users"][suid]["username"] = username
        return STATE["users"][suid]

def check_ban(uid):
    if is_general(uid):
        return False, 0
    u = get_user(uid)
    now_ts = time.time()
    if u.get("ban_until", 0) > now_ts:
        return True, int(u["ban_until"] - now_ts)
    return False, 0

def apply_antimat(uid, text):
    if not STATE["settings"].get("antimat", True) or is_general(uid):
        return False, ""
    low = (text or "").lower()
    if not any(w in low for w in BAD_WORDS):
        return False, ""
    u = get_user(uid)
    now_ts = time.time()
    mute_sec = STATE["settings"].get("mute_minutes", 2) * 60
    autoban_sec = STATE["settings"].get("autoban_hours", 1) * 3600

    if u.get("short_bans", 0) > 0:
        u["short_bans"] += 1
        if u["short_bans"] >= 3:
            u["ban_until"] = now_ts + autoban_sec
            u["short_bans"] = 0
            u["warns"] = 0
            save_state()
            return True, f"⛔ 3 marta 2 daqiqalik blok olganingiz uchun {STATE['settings']['autoban_hours']} soatga bloklandingiz!"
        u["ban_until"] = max(u.get("ban_until", 0), now_ts) + mute_sec
        rem = int((u["ban_until"] - now_ts) // 60) + 1
        save_state()
        return True, f"🚫 Qayta so'kinganingiz uchun yana +{STATE['settings']['mute_minutes']} daqiqa qo'shildi (~{rem} daq, {u['short_bans']}/3)."

    u["warns"] = u.get("warns", 0) + 1
    if u["warns"] < 3:
        save_state()
        return True, f"⚠️ Ogohlantirish ({u['warns']}/3): Iltimos, odob saqlang!"
    else:
        u["warns"] = 0
        u["short_bans"] = 1
        u["ban_until"] = now_ts + mute_sec
        save_state()
        return True, f"🚫 Qoidani 3 marta buzganingiz uchun {STATE['settings']['mute_minutes']} daqiqaga bloklandingiz! (1/3)"

# ==========================================
# O'YIN MANTIQI
# ==========================================
def generate_room_code():
    while True:
        code = str(random.randint(1000, 9999))
        if code not in STATE["rooms"]:
            return code

def create_player_cards():
    return [
        {"cat": cat, "val": random.choice(items), "open": False}
        for cat, items in CARDS_POOL.items()
    ]

def start_game_logic(room):
    sc = random.choice(SCENARIOS)
    room["status"] = "playing"
    room["phase"] = "reveal"
    room["round"] = 1
    room["scenario"] = sc
    room["opened_this_round"] = []
    room["votes"] = {}
    room["defense_target"] = None
    room["retract_votes"] = {}
    room["current_turn_uid"] = room["players"][0]["id"]
    room["phase_deadline"] = time.time() + STATE["settings"]["turn_seconds"]
    room["chat"] = [{"sender": "Tizim", "text": f"🎲 O'yin boshlandi! Ssenariy: {sc['title']}"}]
    for p in room["players"]:
        p["alive"] = True
        p["cards"] = create_player_cards()

def advance_turn_or_vote(room):
    alive_ids = [p["id"] for p in room["players"] if p["alive"]]
    if len(alive_ids) <= 1:
        finish_game(room)
        return
    unopened = [uid for uid in alive_ids if uid not in room["opened_this_round"]]
    if not unopened:
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        room["chat"].append({"sender": "Tizim", "text": f"🗳️ {room['round']}-raund ovoz berish boshlandi!"})
    else:
        room["current_turn_uid"] = unopened[0]
        room["phase_deadline"] = time.time() + STATE["settings"]["turn_seconds"]

def evaluate_votes(room):
    alive_ids = [p["id"] for p in room["players"] if p["alive"]]
    counts = {uid: 0 for uid in alive_ids}
    for _, t_uid in room["votes"].items():
        if int(t_uid) in counts:
            counts[int(t_uid)] += 1
    if not counts or max(counts.values()) == 0:
        room["chat"].append({"sender": "Tizim", "text": "🤷 Hech kim ovoz bermadi. Keyingi raund."})
        next_round(room)
        return
    top_uid = max(counts, key=lambda k: counts[k])
    room["phase"] = "defense"
    room["defense_target"] = top_uid
    room["retract_votes"] = {}
    room["phase_deadline"] = time.time() + STATE["settings"]["defense_seconds"]
    t_name = next((p["name"] for p in room["players"] if p["id"] == top_uid), "O'yinchi")
    room["chat"].append({"sender": "Tizim", "text": f"⚖️ {t_name} ({counts[top_uid]} ovoz) o'zini oqlamoqda ({STATE['settings']['defense_seconds']}s)!"})

def finish_defense(room):
    target_uid = room["defense_target"]
    alive_ids = [p["id"] for p in room["players"] if p["alive"]]
    final_votes = {}
    for v_uid, t_uid in room["votes"].items():
        if room["retract_votes"].get(str(v_uid)) is True:
            continue
        t_int = int(t_uid)
        if t_int in alive_ids:
            final_votes[t_int] = final_votes.get(t_int, 0) + 1

    if not final_votes or max(final_votes.values()) == 0:
        room["chat"].append({"sender": "Tizim", "text": "🔄 Ovozlar qaytarib olindi! Qayta ovoz berish."})
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        return

    new_top = max(final_votes, key=lambda k: final_votes[k])
    top_val = final_votes[new_top]
    ties = [u for u, c in final_votes.items() if c == top_val]

    if len(ties) > 1 or new_top != target_uid:
        room["chat"].append({"sender": "Tizim", "text": "🔄 Ovozlar o'zgardi! Qayta ovoz berish."})
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        return

    for p in room["players"]:
        if p["id"] == target_uid:
            p["alive"] = False
            for c in p["cards"]:
                c["open"] = True
            room["chat"].append({"sender": "Tizim", "text": f"❌ {p['name']} bunkerdan chiqarildi!"})
            break

    next_round(room)

def next_round(room):
    alive = [p for p in room["players"] if p["alive"]]
    if len(alive) <= 1 or (len(room["players"]) >= 4 and len(alive) <= 2):
        finish_game(room)
        return
    room["round"] += 1
    room["phase"] = "reveal"
    room["opened_this_round"] = []
    room["votes"] = {}
    room["defense_target"] = None
    room["retract_votes"] = {}
    room["current_turn_uid"] = alive[0]["id"]
    room["phase_deadline"] = time.time() + STATE["settings"]["turn_seconds"]
    room["chat"].append({"sender": "Tizim", "text": f"🎬 {room['round']}-raund boshlandi! Istalgan kartangizni oching."})

def finish_game(room):
    room["status"] = "ended"
    room["phase"] = "ended"
    winners = [p for p in room["players"] if p["alive"]]
    win_names = ", ".join(p["name"] for p in winners) or "Hech kim"
    reward = STATE["settings"]["win_coins"]
    for p in room["players"]:
        u = get_user(p["id"])
        u["games"] += 1
        if p["alive"]:
            u["wins"] += 1
            u["coins"] += reward
    save_state()
    room["chat"].append({"sender": "Tizim", "text": f"🏆 O'yin tugadi! G'oliblar: {win_names} (+{reward} tanga)"})

def background_ticker():
    while True:
        time.sleep(1)
        now_ts = time.time()
        with LOCK:
            for code, room in list(STATE["rooms"].items()):
                if room["status"] != "playing":
                    continue
                if now_ts < room.get("phase_deadline", now_ts + 999):
                    continue
                if room["phase"] == "reveal":
                    cur_uid = room.get("current_turn_uid")
                    for p in room["players"]:
                        if p["id"] == cur_uid and p["alive"]:
                            closed = [c for c in p["cards"] if not c["open"]]
                            if closed:
                                ch = random.choice(closed)
                                ch["open"] = True
                                room["chat"].append({"sender": "Tizim", "text": f"⏰ {p['name']} vaqti tugadi: {ch['cat']} — {ch['val']}"})
                            room["opened_this_round"].append(cur_uid)
                            break
                    advance_turn_or_vote(room)
                elif room["phase"] == "vote":
                    evaluate_votes(room)
                elif room["phase"] == "defense":
                    finish_defense(room)

threading.Thread(target=background_ticker, daemon=True).start()

# ==========================================
# TO'LIQ MINI APP (HTML + CSS + JS)
# ==========================================
MINIAPP_HTML = """<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>BUNKER Mini App</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  :root {
    --bg: #0b1120; --card: #162032; --card2: #1e293b; --accent: #f59e0b;
    --green: #10b981; --red: #ef4444; --blue: #3b82f6; --text: #f8fafc; --muted: #94a3b8;
  }
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 14px; padding-bottom: 85px; }
  .top-bar { display: flex; justify-content: space-between; align-items: center; background: var(--card); padding: 12px 14px; border-radius: 14px; border: 1px solid #263348; margin-bottom: 14px; }
  .logo { font-weight: 900; font-size: 18px; letter-spacing: 1px; color: var(--accent); }
  .coins { background: rgba(245,158,11,0.15); border: 1px solid var(--accent); color: var(--accent); padding: 4px 10px; border-radius: 20px; font-weight: 700; font-size: 13px; }
  .box { background: var(--card); border: 1px solid #263348; border-radius: 16px; padding: 14px; margin-bottom: 12px; }
  .title { font-size: 15px; font-weight: 800; margin-bottom: 8px; color: var(--text); }
  .sub { font-size: 13px; color: var(--muted); line-height: 1.4; }
  .btn { width: 100%; padding: 13px; border: none; border-radius: 12px; font-weight: 800; font-size: 14px; cursor: pointer; margin-top: 8px; transition: 0.15s; }
  .btn:active { transform: scale(0.98); }
  .btn-primary { background: var(--accent); color: #000; }
  .btn-green { background: var(--green); color: #000; }
  .btn-red { background: var(--red); color: #fff; }
  .btn-blue { background: var(--blue); color: #fff; }
  .btn-dark { background: var(--card2); color: var(--text); border: 1px solid #334155; }
  .row { display: flex; gap: 8px; align-items: center; }
  .inp { width: 100%; padding: 12px; border-radius: 12px; border: 1px solid #334155; background: #0b1120; color: #fff; font-size: 15px; margin-top: 6px; }
  .code-big { font-size: 32px; font-weight: 900; letter-spacing: 6px; text-align: center; color: var(--accent); background: #0b1120; padding: 12px; border-radius: 12px; border: 1px dashed var(--accent); margin: 10px 0; }
  .badge { background: #263348; padding: 4px 10px; border-radius: 20px; font-size: 12px; font-weight: 700; }
  .timer { background: var(--accent); color: #000; padding: 4px 12px; border-radius: 20px; font-weight: 900; font-size: 13px; }
  .player-item { background: var(--card2); border-radius: 12px; padding: 10px 12px; margin-bottom: 8px; border-left: 4px solid var(--green); }
  .player-item.dead { opacity: 0.5; border-left-color: var(--red); }
  .player-item.turn { border: 1px solid var(--accent); }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }
  .chip { background: #0b1120; border: 1px solid #334155; padding: 4px 8px; border-radius: 8px; font-size: 12px; }
  .cards-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 8px; }
  .g-card { background: var(--card2); border: 1px solid #3b4b63; border-radius: 12px; padding: 10px; text-align: left; color: #fff; cursor: pointer; }
  .g-card.open { border-color: var(--green); background: rgba(16,185,129,0.12); }
  .g-card:disabled { opacity: 0.6; cursor: not-allowed; }
  .chat-box { background: #0b1120; border: 1px solid #263348; border-radius: 12px; padding: 10px; max-height: 170px; overflow-y: auto; font-size: 13px; }
  .nav-bar { position: fixed; bottom: 0; left: 0; right: 0; background: var(--card); border-top: 1px solid #263348; display: flex; justify-content: space-around; padding: 8px 4px; z-index: 99; }
  .nav-btn { background: none; border: none; color: var(--muted); font-size: 11px; font-weight: 700; display: flex; flex-direction: column; align-items: center; gap: 3px; cursor: pointer; }
  .nav-btn.active { color: var(--accent); }
  .alert { background: rgba(245,158,11,0.15); border: 1px solid var(--accent); padding: 10px; border-radius: 12px; font-size: 13px; margin-bottom: 10px; }
</style>
</head>
<body>
<div id="app">
  <div style="text-align:center;padding:50px 20px;color:#94a3b8;">
    <div style="font-size:36px;margin-bottom:10px;">☢️</div>
    <div style="font-weight:800;color:#f8fafc;">BUNKER yuklanmoqda...</div>
  </div>
</div>

<script>
const INITIAL_DATA = __INITIAL_STATE_JSON__;

const tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
if (tg) {
  try { tg.ready(); tg.expand(); } catch (e) {}
}

let UID = INITIAL_DATA.user.id;
let UNAME = INITIAL_DATA.user.name;
let UUSER = INITIAL_DATA.user.username || "";

function syncTelegramUser() {
  if (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.id) {
    UID = Number(tg.initDataUnsafe.user.id);
    UNAME = tg.initDataUnsafe.user.first_name || "O'yinchi";
    UUSER = tg.initDataUnsafe.user.username || "";
    try {
      localStorage.setItem("bunker_uid", String(UID));
      localStorage.setItem("bunker_uname", UNAME);
    } catch (e) {}
  } else {
    try {
      const saved = Number(localStorage.getItem("bunker_uid") || 0);
      if (saved > 0 && UID === 100001) {
        UID = saved;
        UNAME = localStorage.getItem("bunker_uname") || "O'yinchi";
      } else if (UID !== 100001) {
        localStorage.setItem("bunker_uid", String(UID));
      }
    } catch (e) {}
  }
}

syncTelegramUser();

let TAB = "home";
let STATE = INITIAL_DATA;

function notify(msg) {
  if (!msg) return;
  if (tg && tg.showAlert) {
    try { tg.showAlert(String(msg)); return; } catch (e) {}
  }
  alert(String(msg));
}

async function api(path, body = null) {
  syncTelegramUser();
  const payload = body ? {...body, uid: UID, name: UNAME, username: UUSER} : null;
  const url = body ? path : `${path}?uid=${UID}&name=${encodeURIComponent(UNAME)}&username=${encodeURIComponent(UUSER)}&_t=${Date.now()}`;
  const res = await fetch(url, body ? {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  } : {});
  return await res.json();
}

async function createRoom() {
  const r = await api("/api/create_room", {});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function joinRoom() {
  const inp = document.getElementById("joinCodeInp");
  const code = (inp ? inp.value : "").trim();
  if (!code) return notify("Xona kodini kiriting!");
  const r = await api("/api/join_room", {code});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function leaveRoom() {
  await api("/api/leave_room", {});
  refresh();
}

async function startGame() {
  const r = await api("/api/start_game", {});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function openCard(idx) {
  const r = await api("/api/open_card", {index: idx});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function castVote(target) {
  const r = await api("/api/vote", {target});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function retractVote(retract) {
  const r = await api("/api/retract", {retract});
  if (!r.ok) return notify(r.error);
  refresh();
}

async function sendChat() {
  const inp = document.getElementById("chatInp");
  if (!inp || !inp.value.trim()) return;
  const text = inp.value.trim();
  inp.value = "";
  const r = await api("/api/chat", {text});
  if (!r.ok && r.error) notify(r.error);
  refresh();
}

async function claimDaily() {
  const r = await api("/api/daily_bonus", {});
  notify(r.msg || r.error);
  refresh();
}

async function requestBonus() {
  const r = await api("/api/request_bonus", {});
  notify(r.msg || r.error);
  refresh();
}

async function adminAction(act, extra = {}) {
  const r = await api("/api/admin_action", {act, ...extra});
  if (r.msg) notify(r.msg);
  if (r.error) notify(r.error);
  refresh();
}

function setTab(t) {
  TAB = t;
  render();
}

function render() {
  try {
    if (!STATE) return;
    const el = document.getElementById("app");
    const u = STATE.user;
    const room = STATE.room;
    const isAdm = STATE.is_general;

    const activeEl = document.activeElement;
    const activeId = activeEl ? activeEl.id : "";
    const activeVal = activeEl ? activeEl.value : "";

    let html = `
      <div class="top-bar">
        <div class="logo">☢️ BUNKER</div>
        <div class="coins">🪙 ${isAdm ? "♾️ Cheksiz" : u.coins + " tanga"}</div>
      </div>
    `;

    if (TAB === "home") {
      if (!room) {
        html += `
          <div class="box">
            <div class="title">👋 Salom, ${u.name}!</div>
            <div class="sub">Yangi o'yin xonasi yarating yoki do'stingizning 4 xonali kodini kiriting.</div>
            <button class="btn btn-primary" onclick="createRoom()">➕ Yangi xona yaratish</button>
          </div>
          <div class="box">
            <div class="title">🔑 Kod bilan xonaga kirish</div>
            <input id="joinCodeInp" class="inp" type="number" placeholder="Masalan: 4821">
            <button class="btn btn-green" onclick="joinRoom()">🚪 Xonaga kirish</button>
          </div>
        `;
      } else if (room.status === "waiting") {
        const isHost = room.host_id === UID;
        html += `
          <div class="box">
            <div class="row" style="justify-content:space-between">
              <span class="title" style="margin:0">⏳ Kutish xonasi</span>
              <span class="badge">${room.players.length} o'yinchi</span>
            </div>
            <div class="code-big">${room.code}</div>
            <div class="sub" style="text-align:center">Do'stlaringizga shu 4 xonali kodni yuboring!</div>
            ${isHost ? `<button class="btn btn-green" onclick="startGame()">🚀 O'yinni boshlash</button>` : `<div class="alert" style="margin-top:10px">Xona egasi o'yinni boshlashini kuting...</div>`}
            <button class="btn btn-red" onclick="leaveRoom()">🚪 Xonadan chiqish</button>
          </div>
          <div class="box">
            <div class="title">👥 Xonadagi o'yinchilar</div>
            ${room.players.map((p, i) => `<div class="player-item"><b>${i+1}. ${p.name}</b> ${p.id === room.host_id ? '👑' : ''}</div>`).join("")}
          </div>
        `;
      } else {
        const me = room.players.find(p => p.id === UID);
        const amAlive = me ? me.alive : false;
        let phaseName = room.phase === "reveal" ? "Karta ochish" : (room.phase === "vote" ? "Ovoz berish" : (room.phase === "defense" ? "O'zini oqlash" : "Yakunlandi"));

        html += `
          <div class="box">
            <div class="row" style="justify-content:space-between">
              <span class="badge">🏠 ${room.code} • ${room.round}-raund</span>
              <span class="badge">${phaseName}</span>
              ${room.status === "playing" ? `<span class="timer">⏳ ${room.time_left}s</span>` : ""}
            </div>
            ${room.scenario ? `<div class="sub" style="margin-top:8px"><b>🌪️ ${room.scenario.title}:</b> ${room.scenario.bunker}</div>` : ""}
          </div>
        `;

        if (room.status === "playing" && room.phase === "reveal") {
          const tp = room.players.find(p => p.id === room.current_turn_uid);
          if (room.current_turn_uid === UID) {
            html += `<div class="alert">🟢 <b>SIZNING NAVBATINGIZ!</b> Pastdagi yopiq kartalaringizdan xohlagan bittasini bosing.</div>`;
          } else if (tp) {
            html += `<div class="alert">⏳ Hozir <b>${tp.name}</b> karta tanlamoqda...</div>`;
          }
        }

        if (room.status === "playing" && room.phase === "vote" && amAlive) {
          html += `<div class="box"><div class="title">🗳️ Kimni bunkerdan chiqaramiz?</div>`;
          room.players.filter(p => p.alive && p.id !== UID).forEach(p => {
            const voted = room.my_vote === p.id;
            html += `<button class="btn ${voted ? 'btn-red' : 'btn-primary'}" onclick="castVote(${p.id})">${voted ? '✅ Ovoz berildi: ' : '👉 '} ${p.name}</button>`;
          });
          html += `</div>`;
        }

        if (room.status === "playing" && room.phase === "defense") {
          const dp = room.players.find(p => p.id === room.defense_target);
          html += `<div class="box"><div class="title">⚖️ ${dp ? dp.name : ''} o'zini oqlamoqda!</div>`;
          if (room.i_voted_for_target) {
            html += `<div class="row">
              <button class="btn btn-green" onclick="retractVote(true)">🔄 Ovozni qaytarish</button>
              <button class="btn btn-red" onclick="retractVote(false)">✊ Ovozda qolish</button>
            </div>`;
          } else {
            html += `<div class="sub">Nomzodning gapini tinglang. Ovoz berganlar fikrini o'zgartirishi mumkin.</div>`;
          }
          html += `</div>`;
        }

        if (room.status === "ended") {
          html += `<div class="box">
            ${room.host_id === UID ? `<button class="btn btn-green" onclick="startGame()">🔄 Qayta o'ynash</button>` : ""}
            <button class="btn btn-red" onclick="leaveRoom()">🚪 Xonadan chiqish</button>
          </div>`;
        }

        html += `<div class="box"><div class="title">👥 O'yinchilar</div>`;
        room.players.forEach(p => {
          const isTurn = room.status === "playing" && room.phase === "reveal" && room.current_turn_uid === p.id;
          const openCards = (p.cards || []).filter(c => c.open);
          html += `
            <div class="player-item ${p.alive ? '' : 'dead'} ${isTurn ? 'turn' : ''}">
              <div class="row" style="justify-content:space-between">
                <b>${p.alive ? '🟢' : '💀'} ${p.name} ${p.id === UID ? '(Siz)' : ''}</b>
                <span style="font-size:12px;color:var(--accent)">${isTurn ? '⏳ Navbatda' : (p.alive ? '' : 'Chiqarilgan')}</span>
              </div>
              <div class="chips">
                ${openCards.length ? openCards.map(c => `<span class="chip"><b>${c.cat}:</b> ${c.val}</span>`).join("") : '<span class="chip" style="color:var(--muted)">Karta ochilmagan</span>'}
              </div>
            </div>
          `;
        });
        html += `</div>`;

        if (me && me.cards && me.cards.length) {
          const canOpen = room.status === "playing" && room.phase === "reveal" && room.current_turn_uid === UID && amAlive;
          html += `<div class="box"><div class="title">🃏 Mening kartalarim</div><div class="cards-grid">`;
          me.cards.forEach((c, idx) => {
            html += `
              <button class="g-card ${c.open ? 'open' : ''}" ${(!canOpen || c.open) ? 'disabled' : ''} onclick="openCard(${idx})">
                <div style="font-size:11px;color:var(--muted)">${c.open ? '✅ Ochilgan' : '🔒 Yopiq'} • ${c.cat}</div>
                <div style="font-size:13px;font-weight:800;margin-top:3px">${c.val}</div>
              </button>
            `;
          });
          html += `</div></div>`;
        }

        html += `<div class="box"><div class="title">💬 Jonli chat</div><div class="chat-box" id="chatBox">`;
        (room.chat || []).slice(-30).forEach(m => {
          html += `<div style="margin-bottom:5px"><b>${m.sender}:</b> ${m.text}</div>`;
        });
        html += `</div>`;
        if (amAlive || room.status !== "playing") {
          html += `<div class="row" style="margin-top:8px">
            <input id="chatInp" class="inp" style="margin:0" placeholder="Xabar yozing..." onkeydown="if(event.key==='Enter') sendChat()">
            <button class="btn btn-primary" style="width:auto;margin:0;padding:12px 18px" onclick="sendChat()">➤</button>
          </div>`;
        }
        html += `</div>`;
      }
    } else if (TAB === "profile") {
      html += `
        <div class="box">
          <div class="title">👤 Shaxsiy profil</div>
          <div class="sub">🆔 ID: <b>${u.id}</b></div>
          <div class="sub">📛 Ism: <b>${u.name}</b></div>
          <div class="sub">🪙 Balans: <b>${isAdm ? "♾️ Cheksiz" : u.coins + " tanga"}</b></div>
          <div class="sub">🏆 G'alabalar: <b>${u.wins}</b> / ${u.games} o'yin</div>
          <button class="btn btn-green" onclick="claimDaily()">🎁 Kunlik bonus olish (+${STATE.settings.daily_bonus} tanga)</button>
          <button class="btn btn-blue" onclick="requestBonus()">📩 Admindan bonus so'rash</button>
        </div>
      `;
    } else if (TAB === "admin" && isAdm) {
      const s = STATE.settings;
      html += `
        <div class="box">
          <div class="title">👑 GENERAL Boshqaruv Markazi</div>
          <div class="sub">👥 Jami foydalanuvchilar: <b>${STATE.total_users}</b> | 🏠 Faol xonalar: <b>${STATE.active_rooms}</b></div>
          <div class="row">
            <button class="btn btn-dark" onclick="adminAction('min_dn')">Min o'yinchi: ${s.min_players} ➖</button>
            <button class="btn btn-dark" onclick="adminAction('min_up')">Min o'yinchi: ${s.min_players} ➕</button>
          </div>
          <div class="row">
            <button class="btn btn-dark" onclick="adminAction('turn_up')">Karta vaqti: ${s.turn_seconds}s (+15)</button>
            <button class="btn btn-dark" onclick="adminAction('vote_up')">Ovoz vaqti: ${s.vote_seconds}s (+15)</button>
          </div>
          <button class="btn btn-dark" onclick="adminAction('toggle_antimat')">Antimat: ${s.antimat ? '✅ Yoqilgan' : '❌ O'chirilgan'}</button>
          <div class="row">
            <button class="btn btn-dark" onclick="adminAction('daily_up')">Kunlik bonus: ${s.daily_bonus} (+2)</button>
            <button class="btn btn-dark" onclick="adminAction('win_up')">G'alaba: ${s.win_coins} (+10)</button>
          </div>
        </div>
        <div class="box">
          <div class="title">🎁 Bonus berish / Qaytarib olish</div>
          ${STATE.bonus_requests.length ? `<div class="sub">📩 Bonus so'raganlar:</div>` + STATE.bonus_requests.map(r => `
            <div class="row" style="margin-top:6px">
              <button class="btn btn-green" style="margin:0" onclick="adminAction('give_bonus', {target: ${r.id}, amount: 50})">➕ ${r.name} (${r.id}) +50</button>
            </div>
          `).join("") : `<div class="sub">Hozircha bonus so'raganlar yo'q.</div>`}
          <input id="admTargetId" class="inp" type="number" placeholder="Foydalanuvchi ID raqami">
          <input id="admAmount" class="inp" type="number" placeholder="Tanga miqdori (masalan: 100)">
          <div class="row">
            <button class="btn btn-green" onclick="adminAction('give_custom', {target: document.getElementById('admTargetId').value, amount: document.getElementById('admAmount').value})">➕ Bonus berish</button>
            <button class="btn btn-red" onclick="adminAction('take_custom', {target: document.getElementById('admTargetId').value, amount: document.getElementById('admAmount').value})">➖ Qaytarib olish</button>
          </div>
        </div>
      `;
    }

    html += `
      <div class="nav-bar">
        <button class="nav-btn ${TAB==='home'?'active':''}" onclick="setTab('home')">🎮<span>O'yin</span></button>
        <button class="nav-btn ${TAB==='profile'?'active':''}" onclick="setTab('profile')">👤<span>Profil</span></button>
        ${isAdm ? `<button class="nav-btn ${TAB==='admin'?'active':''}" onclick="setTab('admin')">👑<span>Admin</span></button>` : ""}
      </div>
    `;

    el.innerHTML = html;

    if (activeId) {
      const restored = document.getElementById(activeId);
      if (restored) {
        restored.value = activeVal;
        restored.focus();
      }
    }
    const cb = document.getElementById("chatBox");
    if (cb) cb.scrollTop = cb.scrollHeight;
  } catch (err) {
    document.getElementById("app").innerHTML = `<div class="box"><div class="title">⚠️ Xatolik yuz berdi</div><div class="sub">${err.message}</div></div>`;
  }
}

async function refresh() {
  try {
    const data = await api("/api/state");
    if (data && data.ok) {
      STATE = data;
      render();
    }
  } catch (e) {}
}

render();
refresh();
setInterval(refresh, 2500);
</script>
</body>
</html>
"""

# ==========================================
# FLASK ROUTES & API
# ==========================================
@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

def find_user_room(uid):
    for code, room in STATE["rooms"].items():
        if any(p["id"] == uid for p in room["players"]):
            return room
    return None

def build_state_dict(uid, name="O'yinchi", username=""):
    u = get_user(uid, name, username)
    with LOCK:
        room = find_user_room(uid)
        room_data = None
        if room:
            players_safe = []
            for p in room["players"]:
                cards_view = []
                for c in p.get("cards", []):
                    if c["open"] or p["id"] == uid or room["status"] == "ended":
                        cards_view.append(c)
                    else:
                        cards_view.append({"cat": c["cat"], "val": "???", "open": False})
                players_safe.append({
                    "id": p["id"],
                    "name": p["name"],
                    "alive": p["alive"],
                    "cards": cards_view
                })
            my_vote = room.get("votes", {}).get(str(uid))
            i_voted_for_target = (room.get("phase") == "defense" and my_vote == room.get("defense_target"))
            room_data = {
                "code": room["code"],
                "host_id": room["host_id"],
                "status": room["status"],
                "phase": room.get("phase", ""),
                "round": room.get("round", 1),
                "scenario": room.get("scenario"),
                "current_turn_uid": room.get("current_turn_uid"),
                "defense_target": room.get("defense_target"),
                "time_left": max(0, int(room.get("phase_deadline", 0) - time.time())),
                "players": players_safe,
                "chat": room.get("chat", []),
                "my_vote": my_vote,
                "i_voted_for_target": i_voted_for_target
            }
        req_list = []
        for r_uid in STATE["bonus_requests"]:
            ru = STATE["users"].get(str(r_uid), {"name": f"ID {r_uid}"})
            req_list.append({"id": int(r_uid), "name": ru["name"]})

        return {
            "ok": True,
            "user": u,
            "is_general": is_general(uid),
            "settings": STATE["settings"],
            "room": room_data,
            "total_users": len(STATE["users"]),
            "active_rooms": len(STATE["rooms"]),
            "bonus_requests": req_list
        }

def render_webapp():
    try:
        uid = int(float(request.args.get("uid", 0) or 0))
    except Exception:
        uid = 0
    if not uid:
        uid = 100001
    name = request.args.get("name", "O'yinchi")
    username = request.args.get("username", "")
    init_json = json.dumps(build_state_dict(uid, name, username), ensure_ascii=False).replace("</", "<\/")
    page = MINIAPP_HTML.replace("__INITIAL_STATE_JSON__", init_json)
    return render_template_string(page)

@app.route("/")
def index():
    if request.args.get("webapp") == "1" or "Telegram" in request.headers.get("User-Agent", ""):
        return render_webapp()
    return "BUNKER MINI-APP SERVER ISHLAYAPTI!", 200

@app.route("/webapp")
def webapp_route():
    return render_webapp()

@app.route("/api/state")
def api_state():
    try:
        uid = int(float(request.args.get("uid", 0) or 0))
    except Exception:
        uid = 0
    if not uid:
        uid = 100001
    name = request.args.get("name", "O'yinchi")
    username = request.args.get("username", "")
    return jsonify(build_state_dict(uid, name, username))

@app.route("/api/create_room", methods=["POST"])
def api_create_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz {rem} soniyaga bloklangansiz."})
    u = get_user(uid, d.get("name"), d.get("username"))
    with LOCK:
        old = find_user_room(uid)
        if old:
            return jsonify({"ok": True})
        code = generate_room_code()
        STATE["rooms"][code] = {
            "code": code,
            "host_id": uid,
            "status": "waiting",
            "players": [{"id": uid, "name": u["name"], "alive": True, "cards": []}],
            "chat": [{"sender": "Tizim", "text": f"{u['name']} xona yaratdi."}]
        }
        return jsonify({"ok": True})

@app.route("/api/join_room", methods=["POST"])
def api_join_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("code", "")).strip()
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz {rem} soniyaga bloklangansiz."})
    u = get_user(uid, d.get("name"), d.get("username"))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            return jsonify({"ok": False, "error": "Bunday kodli xona topilmadi."})
        if room["status"] != "waiting":
            return jsonify({"ok": False, "error": "Bu xonada o'yin allaqachon boshlangan."})
        if not any(p["id"] == uid for p in room["players"]):
            room["players"].append({"id": uid, "name": u["name"], "alive": True, "cards": []})
            room["chat"].append({"sender": "Tizim", "text": f"{u['name']} xonaga qo'shildi!"})
        return jsonify({"ok": True})

@app.route("/api/leave_room", methods=["POST"])
def api_leave_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    with LOCK:
        room = find_user_room(uid)
        if room:
            room["players"] = [p for p in room["players"] if p["id"] != uid]
            if not room["players"]:
                del STATE["rooms"][room["code"]]
            elif room["host_id"] == uid:
                room["host_id"] = room["players"][0]["id"]
    return jsonify({"ok": True})

@app.route("/api/start_game", methods=["POST"])
def api_start_game():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    with LOCK:
        room = find_user_room(uid)
        if not room or room["host_id"] != uid:
            return jsonify({"ok": False, "error": "Faqat xona egasi boshlay oladi."})
        if len(room["players"]) < STATE["settings"]["min_players"]:
            return jsonify({"ok": False, "error": f"Kamida {STATE['settings']['min_players']} o'yinchi kerak."})
        start_game_logic(room)
        return jsonify({"ok": True})

@app.route("/api/open_card", methods=["POST"])
def api_open_card():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    idx = int(d.get("index", -1))
    with LOCK:
        room = find_user_room(uid)
        if not room or room["status"] != "playing" or room["phase"] != "reveal":
            return jsonify({"ok": False, "error": "Hozir karta ochish vaqti emas."})
        if room.get("current_turn_uid") != uid:
            return jsonify({"ok": False, "error": "Hozir sizning navbatingiz emas!"})
        p = next((x for x in room["players"] if x["id"] == uid and x["alive"]), None)
        if not p or idx < 0 or idx >= len(p["cards"]) or p["cards"][idx]["open"]:
            return jsonify({"ok": False, "error": "Bu kartani ochib bo'lmaydi."})
        p["cards"][idx]["open"] = True
        room["opened_this_round"].append(uid)
        room["chat"].append({"sender": "Tizim", "text": f"🃏 {p['name']} ochdi: {p['cards'][idx]['cat']} — {p['cards'][idx]['val']}"})
        advance_turn_or_vote(room)
        return jsonify({"ok": True})

@app.route("/api/vote", methods=["POST"])
def api_vote():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    target = int(d.get("target", 0))
    with LOCK:
        room = find_user_room(uid)
        if not room or room["phase"] != "vote":
            return jsonify({"ok": False, "error": "Hozir ovoz berish vaqti emas."})
        alive_ids = [p["id"] for p in room["players"] if p["alive"]]
        if uid not in alive_ids or target not in alive_ids or uid == target:
            return jsonify({"ok": False, "error": "Noto'g'ri tanlov."})
        room["votes"][str(uid)] = target
        if len(room["votes"]) >= len(alive_ids):
            evaluate_votes(room)
        return jsonify({"ok": True})

@app.route("/api/retract", methods=["POST"])
def api_retract():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    retract = bool(d.get("retract", False))
    with LOCK:
        room = find_user_room(uid)
        if not room or room["phase"] != "defense":
            return jsonify({"ok": False, "error": "O'zini oqlash tugagan."})
        if room["votes"].get(str(uid)) != room.get("defense_target"):
            return jsonify({"ok": False, "error": "Siz bu nomzodga ovoz bermagansiz."})
        room["retract_votes"][str(uid)] = retract
        voters_for_target = [u for u, t in room["votes"].items() if t == room.get("defense_target")]
        if len(room["retract_votes"]) >= len(voters_for_target):
            finish_defense(room)
        return jsonify({"ok": True})

@app.route("/api/chat", methods=["POST"])
def api_chat():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    text = html.escape((d.get("text") or "").strip()[:200])
    if not text:
        return jsonify({"ok": False})
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz {rem} soniyaga bloklangansiz."})
    trig, warn_msg = apply_antimat(uid, text)
    if trig:
        return jsonify({"ok": False, "error": warn_msg})
    with LOCK:
        room = find_user_room(uid)
        if not room:
            return jsonify({"ok": False})
        p = next((x for x in room["players"] if x["id"] == uid), None)
        if not p:
            return jsonify({"ok": False})
        if room["status"] == "playing" and not p["alive"]:
            return jsonify({"ok": False, "error": "O'yindan chiqqanlar yoza olmaydi."})
        room["chat"].append({"sender": p["name"], "text": text})
        return jsonify({"ok": True})

@app.route("/api/daily_bonus", methods=["POST"])
def api_daily_bonus():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    u = get_user(uid)
    today = now_uz().strftime("%Y-%m-%d")
    if u.get("last_bonus") == today:
        return jsonify({"ok": False, "error": "Bugungi bonusni olib bo'lgansiz!"})
    amt = STATE["settings"]["daily_bonus"]
    u["coins"] += amt
    u["last_bonus"] = today
    save_state()
    return jsonify({"ok": True, "msg": f"🎉 +{amt} tanga kunlik bonus berildi!"})

@app.route("/api/request_bonus", methods=["POST"])
def api_request_bonus():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    suid = str(uid)
    with LOCK:
        if suid not in STATE["bonus_requests"]:
            STATE["bonus_requests"].append(suid)
            save_state()
    if GENERAL_ADMIN_ID:
        u = get_user(uid)
        try:
            bot.send_message(GENERAL_ADMIN_ID, f"🙋‍♂️ <b>{html.escape(u['name'])}</b> (<code>{uid}</code>) Mini App orqali bonus so'radi!")
        except Exception:
            pass
    return jsonify({"ok": True, "msg": "📩 Bonus so'rovingiz adminga yuborildi!"})

@app.route("/api/admin_action", methods=["POST"])
def api_admin_action():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    if not is_general(uid):
        return jsonify({"ok": False, "error": "Ruxsat yo'q."})
    act = d.get("act")
    s = STATE["settings"]
    if act == "min_up":
        s["min_players"] = min(12, s["min_players"] + 1)
    elif act == "min_dn":
        s["min_players"] = max(2, s["min_players"] - 1)
    elif act == "turn_up":
        s["turn_seconds"] = 30 if s["turn_seconds"] >= 90 else s["turn_seconds"] + 15
    elif act == "vote_up":
        s["vote_seconds"] = 30 if s["vote_seconds"] >= 90 else s["vote_seconds"] + 15
    elif act == "toggle_antimat":
        s["antimat"] = not s["antimat"]
    elif act == "daily_up":
        s["daily_bonus"] = 2 if s["daily_bonus"] >= 50 else s["daily_bonus"] + 2
    elif act == "win_up":
        s["win_coins"] = 20 if s["win_coins"] >= 200 else s["win_coins"] + 10
    elif act in ("give_bonus", "give_custom", "take_custom"):
        t_str = str(d.get("target", "")).strip()
        a_str = str(d.get("amount", "")).strip()
        if not t_str.isdigit() or not a_str.isdigit():
            return jsonify({"ok": False, "error": "ID va miqdorni to'g'ri kiriting!"})
        tid, amt = int(t_str), int(a_str)
        tu = get_user(tid)
        if act == "take_custom":
            tu["coins"] = max(0, tu["coins"] - amt)
            save_state()
            return jsonify({"ok": True, "msg": f"✅ {tid} hisobidan -{amt} tanga qaytarib olindi!"})
        else:
            tu["coins"] += amt
            if t_str in STATE["bonus_requests"]:
                STATE["bonus_requests"].remove(t_str)
            save_state()
            try:
                bot.send_message(tid, f"🎉 Sizga admin tomonidan <b>+{amt} tanga</b> berildi!")
            except Exception:
                pass
            return jsonify({"ok": True, "msg": f"✅ {tid} hisobiga +{amt} tanga qo'shildi!"})
    save_state()
    return jsonify({"ok": True})

# ==========================================
# TELEGRAM BOT (OPEN MENU BUTTON + START)
# ==========================================
def setup_menu_button():
    if not BOT_TOKEN or not RAW_URL.startswith("https://"):
        return
    try:
        app_url = f"{RAW_URL}/webapp"
        bot.set_chat_menu_button(
            menu_button=types.MenuButtonWebApp(type="web_app", text="Open", web_app=types.WebAppInfo(url=app_url))
        )
    except Exception:
        pass

@bot.message_handler(commands=["start", "id"])
def handle_start(message):
    uid = message.from_user.id
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    if message.text.startswith("/id"):
        bot.send_message(uid, f"🆔 Sizning ID raqamingiz: <code>{uid}</code>")
        return

    kb = types.InlineKeyboardMarkup()
    if RAW_URL.startswith("https://"):
        app_url = f"{RAW_URL}/webapp?uid={uid}"
        kb.add(types.InlineKeyboardButton("📱 Open (Bunker Mini App)", web_app=types.WebAppInfo(url=app_url)))
        txt = (
            f"👋 Salom, <b>{html.escape(u['name'])}</b>!

"
            "☢️ <b>BUNKER Mini Ilovasi</b> tayyor!
"
            "Pastdagi <b>Open</b> tugmasini bosing — xona yaratish, kod bilan kirish, o'yinni boshlash va o'ynash hammasi ilova ichida!"
        )
    else:
        txt = (
            f"👋 Salom, <b>{html.escape(u['name'])}</b>!

"
            "⚠️ Render Environment Variables bo'limiga <code>WEBAPP_URL</code> (https://...onrender.com) manzilini kiriting, shunda <b>Open</b> tugmasi yonadi."
        )
    bot.send_message(uid, txt, reply_markup=kb)

def run_bot():
    if not BOT_TOKEN:
        return
    setup_menu_button()
    bot.infinity_polling(timeout=30, long_polling_timeout=20)

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)
