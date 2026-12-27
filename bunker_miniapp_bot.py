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
# SOZLAMALAR VA KONFIGURATSIYA
# ==========================================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
WEBAPP_URL = (os.environ.get("WEBAPP_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
GENERAL_ADMIN_ID = int(os.environ.get("GENERAL_ADMIN_ID", "0") or 0)
PORT = int(os.environ.get("PORT", 10000))

UZ_TZ = timezone(timedelta(hours=5))

def now_uz():
    return datetime.now(UZ_TZ)

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
app = Flask(__name__)

# ==========================================
# MA'LUMOTLAR BAZASI
# ==========================================
DATA_FILE = "bunker_miniapp_state.json"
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
    {"title": "Yadroviy qish", "bunker": "Yer osti harbiy bunkeri. 1 yillik oziq-ovqat, suv filtri buzilgan, 4 kishilik joy."},
    {"title": "Zombi pandemiyasi", "bunker": "Sobiq laboratoriya bunkeri. Elektr generatori bor, dori-darmon kam, 4 kishilik joy."},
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
            json.dump(STATE, f, ensure_ascii=False, indent=2)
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
        return True, f"🚫 Qayta so'kinganingiz uchun +{STATE['settings']['mute_minutes']} daqiqa qo'shildi (Jami: ~{rem} daq, {u['short_bans']}/3)."

    u["warns"] = u.get("warns", 0) + 1
    if u["warns"] < 3:
        save_state()
        return True, f"⚠️ Ogohlantirish ({u['warns']}/3): Odob saqlang! 3-martada 2 daqiqa blok beriladi."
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
    cards = []
    for cat, items in CARDS_POOL.items():
        cards.append({"cat": cat, "val": random.choice(items), "open": False})
    return cards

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
    if len(alive_ids) <= 2:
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
    for v_uid, t_uid in room["votes"].items():
        if int(t_uid) in counts:
            counts[int(t_uid)] += 1
    if not counts or max(counts.values()) == 0:
        room["chat"].append({"sender": "Tizim", "text": "🤷 Hech kim ovoz bermadi. Keyingi raund!"})
        next_round(room)
        return
    top_uid = max(counts, key=lambda k: counts[k])
    room["phase"] = "defense"
    room["defense_target"] = top_uid
    room["retract_votes"] = {}
    room["phase_deadline"] = time.time() + STATE["settings"]["defense_seconds"]
    target_name = next((p["name"] for p in room["players"] if p["id"] == top_uid), "O'yinchi")
    room["chat"].append({"sender": "Tizim", "text": f"⚖️ Eng ko'p ovoz: {target_name} ({counts[top_uid]}). O'zini oqlash: {STATE['settings']['defense_seconds']}s!"})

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
        room["chat"].append({"sender": "Tizim", "text": "🔄 Ovozlar qaytarildi! Qayta ovoz berish."})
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
    if len(alive) <= 2:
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
    room["chat"].append({"sender": "Tizim", "text": f"🎬 {room['round']}-raund! Istalgan bitta kartangizni oching."})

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
                                chosen = random.choice(closed)
                                chosen["open"] = True
                                room["chat"].append({"sender": "Tizim", "text": f"⏰ {p['name']} vaqti tugadi: {chosen['cat']} — {chosen['val']}"})
                            room["opened_this_round"].append(cur_uid)
                            break
                    advance_turn_or_vote(room)
                elif room["phase"] == "vote":
                    evaluate_votes(room)
                elif room["phase"] == "defense":
                    finish_defense(room)

threading.Thread(target=background_ticker, daemon=True).start()

# ==========================================
# TO'LIQ MINI APP (BARCHA FUNKSIYALAR SHU YERDA)
# ==========================================
MINIAPP_HTML = """<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>BUNKER — Mini Ilova</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  :root {
    --bg: #0b1120; --card: #1e293b; --card2: #0f172a; --accent: #f59e0b;
    --green: #10b981; --red: #ef4444; --blue: #3b82f6; --text: #f8fafc; --muted: #94a3b8;
  }
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 14px; padding-bottom: 85px; }
  .topbar { display: flex; justify-content: space-between; align-items: center; background: var(--card); padding: 10px 14px; border-radius: 14px; margin-bottom: 14px; border: 1px solid #334155; }
  .logo { font-weight: 900; font-size: 18px; color: var(--accent); letter-spacing: 1px; }
  .coins { background: rgba(245,158,11,0.15); color: var(--accent); padding: 5px 12px; border-radius: 20px; font-weight: 700; font-size: 13px; }
  .box { background: var(--card); border-radius: 14px; padding: 14px; margin-bottom: 12px; border: 1px solid #334155; }
  .title { font-size: 15px; font-weight: 700; margin-bottom: 8px; color: var(--accent); }
  .btn { width: 100%; padding: 13px; border: none; border-radius: 12px; font-weight: 700; font-size: 15px; cursor: pointer; margin-top: 8px; transition: 0.15s; }
  .btn:active { transform: scale(0.98); }
  .btn-primary { background: var(--accent); color: #000; }
  .btn-green { background: var(--green); color: #000; }
  .btn-red { background: var(--red); color: #fff; }
  .btn-blue { background: var(--blue); color: #fff; }
  .btn-dark { background: #334155; color: #fff; }
  .row { display: flex; gap: 8px; align-items: center; }
  .inp { width: 100%; padding: 12px; border-radius: 12px; border: 1px solid #475569; background: var(--card2); color: #fff; font-size: 15px; margin-top: 6px; }
  .badge { background: #334155; padding: 4px 10px; border-radius: 20px; font-size: 12px; font-weight: 600; }
  .timer { background: var(--accent); color: #000; font-weight: 800; padding: 4px 12px; border-radius: 20px; }
  .player-card { background: var(--card); border-radius: 12px; padding: 10px; margin-bottom: 8px; border-left: 4px solid var(--green); }
  .player-card.dead { opacity: 0.55; border-left-color: var(--red); }
  .player-card.turn { border: 1px solid var(--accent); box-shadow: 0 0 12px rgba(245,158,11,0.25); }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }
  .chip { background: var(--card2); border: 1px solid #334155; padding: 4px 8px; border-radius: 8px; font-size: 12px; }
  .my-cards { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .m-card { background: var(--card); border: 1px solid #475569; border-radius: 10px; padding: 10px; text-align: left; color: var(--text); cursor: pointer; }
  .m-card.open { border-color: var(--green); background: rgba(16,185,129,0.12); }
  .m-card:disabled { opacity: 0.6; cursor: not-allowed; }
  .chat-box { background: var(--card2); border-radius: 10px; padding: 10px; max-height: 160px; overflow-y: auto; font-size: 13px; border: 1px solid #334155; }
  .nav { position: fixed; bottom: 0; left: 0; right: 0; background: var(--card); border-top: 1px solid #334155; display: flex; justify-content: space-around; padding: 8px 0; z-index: 99; }
  .nav button { background: none; border: none; color: var(--muted); font-size: 12px; font-weight: 700; cursor: pointer; padding: 6px 12px; }
  .nav button.active { color: var(--accent); }
  .alert { background: rgba(245,158,11,0.15); border: 1px solid var(--accent); padding: 10px; border-radius: 10px; margin-bottom: 10px; font-size: 13px; }
</style>
</head>
<body>
<div id="app">Yuklanmoqda...</div>

<script>
const tg = window.Telegram.WebApp;
tg.ready();
tg.expand();

const tgUser = (tg.initDataUnsafe && tg.initDataUnsafe.user) ? tg.initDataUnsafe.user : {};
const UID = Number(tgUser.id || new URLSearchParams(window.location.search).get("uid") || 999999);
const UNAME = [tgUser.first_name, tgUser.last_name].filter(Boolean).join(" ") || "O'yinchi";
const UHANDLE = tgUser.username || "";

let TAB = "home"; // home | profile | admin
let ACTIVE_ROOM = "";

async function api(path, body = null) {
  const payload = body ? {...body, uid: UID, name: UNAME, username: UHANDLE, room: ACTIVE_ROOM} : null;
  const opts = body ? {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  } : {};
  const url = body ? path : `${path}?uid=${UID}&name=${encodeURIComponent(UNAME)}&room=${ACTIVE_ROOM}`;
  const res = await fetch(url, opts);
  return await res.json();
}

function showMsg(txt) {
  if (tg.showAlert) tg.showAlert(txt);
  else alert(txt);
}

async function createRoom() {
  const r = await api("/api/create_room", {});
  if (r.ok) { ACTIVE_ROOM = r.code; TAB = "home"; refresh(); }
  else showMsg(r.error || "Xatolik");
}

async function joinRoom() {
  const code = (document.getElementById("joinCodeInp")?.value || "").trim();
  if (!code) return showMsg("4 xonali kodni kiriting!");
  const r = await api("/api/join_room", {code});
  if (r.ok) { ACTIVE_ROOM = code; TAB = "home"; refresh(); }
  else showMsg(r.error || "Xona topilmadi");
}

async function leaveRoom() {
  await api("/api/leave_room", {});
  ACTIVE_ROOM = "";
  refresh();
}

async function startGame() {
  const r = await api("/api/start_game", {});
  if (!r.ok) showMsg(r.error || "Boshlab bo'lmadi");
  refresh();
}

async function openCard(idx) {
  const r = await api("/api/open_card", {index: idx});
  if (!r.ok) showMsg(r.error || "Xatolik");
  refresh();
}

async function castVote(target) {
  const r = await api("/api/vote", {target});
  if (!r.ok) showMsg(r.error || "Xatolik");
  refresh();
}

async function retractVote(retract) {
  const r = await api("/api/retract", {retract});
  if (!r.ok) showMsg(r.error || "Xatolik");
  refresh();
}

async function sendChat() {
  const inp = document.getElementById("chatInp");
  if (!inp || !inp.value.trim()) return;
  const text = inp.value.trim();
  inp.value = "";
  const r = await api("/api/chat", {text});
  if (!r.ok && r.error) showMsg(r.error);
  refresh();
}

async function claimBonus() {
  const r = await api("/api/claim_bonus", {});
  showMsg(r.message || r.error);
  refresh();
}

async function requestBonus() {
  const r = await api("/api/request_bonus", {});
  showMsg(r.message || "So'rov yuborildi");
  refresh();
}

async function adminAction(act, extra = {}) {
  const r = await api("/api/admin_action", {act, ...extra});
  if (r.message) showMsg(r.message);
  if (r.error) showMsg(r.error);
  refresh();
}

function render(data) {
  const el = document.getElementById("app");
  if (!data.ok) return;
  const u = data.user;
  const r = data.room;
  if (r && r.code) ACTIVE_ROOM = r.code;
  else ACTIVE_ROOM = "";

  const balText = data.is_general ? "♾️ Cheksiz" : `${u.coins} 🪙`;

  let html = `
    <div class="topbar">
      <div class="logo">☢️ BUNKER</div>
      <div class="coins">${balText}</div>
    </div>
  `;

  if (TAB === "home") {
    if (!r) {
      html += `
        <div class="box">
          <div class="title">🎮 Yangi o'yin boshlash</div>
          <p style="font-size:13px;color:var(--muted);margin:0 0 10px">Xona yarating va 4 xonali kodni do'stlaringizga yuboring.</p>
          <button class="btn btn-primary" onclick="createRoom()">➕ Xona yaratish</button>
        </div>
        <div class="box">
          <div class="title">🔑 Xonaga qo'shilish</div>
          <input id="joinCodeInp" class="inp" type="number" placeholder="4 xonali xona kodini yozing...">
          <button class="btn btn-blue" onclick="joinRoom()">🚪 Xonaga kirish</button>
        </div>
      `;
    } else if (r.status === "waiting") {
      const isHost = r.host_id === UID;
      html += `
        <div class="box">
          <div class="row" style="justify-content:space-between">
            <span class="title" style="margin:0">🏠 Kutish xonasi</span>
            <span class="badge">Kod: ${r.code}</span>
          </div>
          <p style="font-size:13px;color:var(--muted)">O'yinchilar (${r.players.length} kishi):</p>
          ${r.players.map((p, i) => `<div style="padding:6px 0;border-bottom:1px solid #334155">${i+1}. <b>${p.name}</b> ${p.id === r.host_id ? '👑' : ''}</div>`).join('')}
          ${isHost ? `<button class="btn btn-green" onclick="startGame()">🚀 O'yinni boshlash</button>` : `<div class="alert" style="margin-top:10px">⏳ Xona egasi o'yinni boshlashini kuting...</div>`}
          <button class="btn btn-dark" onclick="leaveRoom()">🚪 Xonadan chiqish</button>
        </div>
      `;
    } else {
      const me = r.players.find(p => p.id === UID);
      const amAlive = me ? me.alive : false;
      let phaseName = r.phase === "reveal" ? `${r.round}-raund • Karta ochish` : (r.phase === "vote" ? `${r.round}-raund • Ovoz berish` : (r.phase === "defense" ? "O'zini oqlash" : "Yakunlandi"));

      html += `
        <div class="box">
          <div class="row" style="justify-content:space-between">
            <span class="badge">Kod: ${r.code}</span>
            <span class="badge">${phaseName}</span>
            ${r.status === "playing" ? `<span class="timer">⏳ ${r.time_left}s</span>` : ""}
          </div>
          ${r.scenario ? `<div style="font-size:13px;margin-top:8px;color:#cbd5e1"><b>🌪️ ${r.scenario.title}:</b> ${r.scenario.bunker}</div>` : ""}
        </div>
      `;

      if (r.status === "playing" && r.phase === "reveal") {
        const turnP = r.players.find(p => p.id === r.current_turn_uid);
        if (r.current_turn_uid === UID) {
          html += `<div class="alert">🟢 <b>SIZNING NAVBATINGIZ!</b> Pastdagi kartalaringizdan istalgan bittasini tanlang.</div>`;
        } else if (turnP) {
          html += `<div class="alert">⏳ Hozir <b>${turnP.name}</b> karta tanlamoqda...</div>`;
        }
      }

      if (r.status === "playing" && r.phase === "vote" && amAlive) {
        html += `<div class="box"><div class="title">🗳️ Kimni bunkerdan chiqaramiz?</div>`;
        r.players.filter(p => p.alive && p.id !== UID).forEach(p => {
          const voted = r.my_vote === p.id;
          html += `<button class="btn ${voted ? 'btn-red' : 'btn-primary'}" onclick="castVote(${p.id})">${voted ? '✅ Tanlandi: ' : '👉 '} ${p.name}</button>`;
        });
        html += `</div>`;
      }

      if (r.status === "playing" && r.phase === "defense") {
        const defP = r.players.find(p => p.id === r.defense_target);
        html += `<div class="box"><div class="title">⚖️ ${defP ? defP.name : ''} o'zini oqlamoqda!</div>`;
        if (r.i_voted_for_target) {
          html += `
            <div class="row">
              <button class="btn btn-green" onclick="retractVote(true)">🔄 Ovozni qaytarish</button>
              <button class="btn btn-red" onclick="retractVote(false)">✊ Ovozda qolish</button>
            </div>
          `;
        }
        html += `</div>`;
      }

      html += `<div class="title">👥 O'yinchilar jadvali</div>`;
      r.players.forEach(p => {
        const isTurn = r.status === "playing" && r.phase === "reveal" && r.current_turn_uid === p.id;
        const openCards = (p.cards || []).filter(c => c.open);
        html += `
          <div class="player-card ${p.alive ? '' : 'dead'} ${isTurn ? 'turn' : ''}">
            <div class="row" style="justify-content:space-between;font-weight:700">
              <span>${p.alive ? '🟢' : '💀'} ${p.name} ${p.id === UID ? '(Siz)' : ''}</span>
              <span style="font-size:12px;color:var(--accent)">${isTurn ? '⏳ Navbatda' : (p.alive ? '' : 'Chiqarilgan')}</span>
            </div>
            <div class="chips">
              ${openCards.length ? openCards.map(c => `<span class="chip"><b>${c.cat}:</b> ${c.val}</span>`).join('') : '<span class="chip" style="color:#64748b">Karta ochilmagan</span>'}
            </div>
          </div>
        `;
      });

      if (me && me.cards && me.cards.length) {
        const canOpen = r.status === "playing" && r.phase === "reveal" && r.current_turn_uid === UID && amAlive;
        html += `<div class="title">🃏 Mening kartalarim</div><div class="my-cards">`;
        me.cards.forEach((c, idx) => {
          html += `
            <button class="m-card ${c.open ? 'open' : ''}" ${(!canOpen || c.open) ? 'disabled' : ''} onclick="openCard(${idx})">
              <div style="font-size:11px;color:var(--muted)">${c.open ? '✅ Ochilgan' : '🔒 Yopiq'} • ${c.cat}</div>
              <div style="font-size:13px;font-weight:700;margin-top:3px">${c.val}</div>
            </button>
          `;
        });
        html += `</div>`;
      }

      html += `<div class="title" style="margin-top:14px">💬 Xona chati</div><div class="chat-box" id="chatBox">`;
      (r.chat || []).slice(-25).forEach(m => {
        html += `<div style="margin-bottom:5px"><b>${m.sender}:</b> ${m.text}</div>`;
      });
      html += `</div>`;
      if (amAlive || r.status !== "playing") {
        html += `
          <div class="row" style="margin-top:8px">
            <input id="chatInp" class="inp" style="margin:0" placeholder="Xabar yozing..." onkeydown="if(event.key==='Enter') sendChat()">
            <button class="btn btn-primary" style="width:auto;margin:0;padding:12px 18px" onclick="sendChat()">➤</button>
          </div>
        `;
      }
      if (r.status === "ended") {
        html += `<button class="btn btn-dark" style="margin-top:12px" onclick="leaveRoom()">🏠 Bosh menyuga qaytish</button>`;
      }
    }
  } else if (TAB === "profile") {
    html += `
      <div class="box">
        <div class="title">👤 Shaxsiy profil</div>
        <div>🆔 ID: <b>${u.id}</b></div>
        <div style="margin-top:6px">📛 Ism: <b>${u.name}</b></div>
        <div style="margin-top:6px">🪙 Balans: <b>${balText}</b></div>
        <div style="margin-top:6px">🏆 G'alabalar: <b>${u.wins}</b> / ${u.games} o'yin</div>
      </div>
      <div class="box">
        <div class="title">🎁 Bonuslar</div>
        <button class="btn btn-green" onclick="claimBonus()">🎁 Kunlik avto-bonusni olish</button>
        <button class="btn btn-blue" onclick="requestBonus()">📩 Admindan bonus so'rash</button>
      </div>
    `;
  } else if (TAB === "admin" && data.is_general) {
    const s = data.settings;
    html += `
      <div class="box">
        <div class="title">👑 GENERAL boshqaruv markazi</div>
        <div style="font-size:13px;color:var(--muted)">Jami o'yinchilar: <b>${data.stats.users}</b> • Faol xonalar: <b>${data.stats.rooms}</b></div>
      </div>
      <div class="box">
        <div class="title">🎮 O'yin va Antimat sozlamalari</div>
        <div class="row"><button class="btn btn-dark" onclick="adminAction('min_dn')">➖ Min o'yinchi (${s.min_players})</button><button class="btn btn-dark" onclick="adminAction('min_up')">➕</button></div>
        <button class="btn ${s.antimat ? 'btn-green' : 'btn-red'}" onclick="adminAction('toggle_antimat')">Antimat: ${s.antimat ? '✅ Yoqilgan' : '❌ Ochirilgan'}</button>
        <div class="row"><button class="btn btn-dark" onclick="adminAction('daily_up')">Kunlik bonus: ${s.daily_bonus} 🪙 (+2)</button><button class="btn btn-dark" onclick="adminAction('win_up')">G'alaba: ${s.win_coins} 🪙 (+10)</button></div>
      </div>
      <div class="box">
        <div class="title">🎁 Tugmali Bonus berish / qaytarib olish</div>
        ${(data.bonus_requests || []).map(req => `
          <div style="padding:8px 0;border-bottom:1px solid #334155">
            <div>🙋‍♂️ <b>${req.name}</b> (ID: ${req.id})</div>
            <div class="row">
              <button class="btn btn-green" onclick="adminAction('give_bonus', {target:${req.id}, amount:50})">+50 🪙</button>
              <button class="btn btn-primary" onclick="adminAction('give_bonus', {target:${req.id}, amount:100})">+100 🪙</button>
              <button class="btn btn-red" onclick="adminAction('take_bonus', {target:${req.id}, amount:50})">-50 🪙</button>
            </div>
          </div>
        `).join('') || '<div style="font-size:13px;color:var(--muted)">Hozircha bonus so\'raganlar yo\'q.</div>'}
        <input id="manUid" class="inp" type="number" placeholder="Boshqa foydalanuvchi ID si...">
        <input id="manAmt" class="inp" type="number" placeholder="Miqdor (masalan: 50)...">
        <div class="row">
          <button class="btn btn-green" onclick="adminAction('give_bonus', {target:Number(document.getElementById('manUid').value), amount:Number(document.getElementById('manAmt').value)})">➕ Bonus berish</button>
          <button class="btn btn-red" onclick="adminAction('take_bonus', {target:Number(document.getElementById('manUid').value), amount:Number(document.getElementById('manAmt').value)})">➖ Qaytarib olish</button>
        </div>
      </div>
    `;
  }

  html += `
    <div class="nav">
      <button class="${TAB === 'home' ? 'active' : ''}" onclick="TAB='home';refresh()">🎮 O'yin</button>
      <button class="${TAB === 'profile' ? 'active' : ''}" onclick="TAB='profile';refresh()">👤 Profil</button>
      ${data.is_general ? `<button class="${TAB === 'admin' ? 'active' : ''}" onclick="TAB='admin';refresh()">👑 Boshqaruv</button>` : ''}
    </div>
  `;

  const activeId = document.activeElement ? document.activeElement.id : "";
  const activeVal = activeId ? document.activeElement.value : "";
  el.innerHTML = html;
  if (activeId && document.getElementById(activeId)) {
    const inp = document.getElementById(activeId);
    inp.value = activeVal;
    inp.focus();
  }
  const cb = document.getElementById("chatBox");
  if (cb) cb.scrollTop = cb.scrollHeight;
}

async function refresh() {
  try {
    const data = await api("/api/state");
    render(data);
  } catch (e) {}
}

refresh();
setInterval(() => {
  if (TAB === "home" && ACTIVE_ROOM) refresh();
}, 2000);
</script>
</body>
</html>
"""

# ==========================================
# FLASK ENDPOINTLARI
# ==========================================
@app.route("/")
def root_page():
    # UptimeRobot va brauzer tekshiruvi uchun 200 OK, Mini App esa /webapp da
    if request.args.get("tgWebAppPlatform") or "Telegram" in request.headers.get("User-Agent", ""):
        return render_template_string(MINIAPP_HTML)
    return "BUNKER MINI-APP SERVER ISHLAYAPTI!", 200

@app.route("/webapp")
def webapp_page():
    return render_template_string(MINIAPP_HTML)

@app.route("/api/state")
def api_state():
    uid = int(request.args.get("uid", 0))
    name = request.args.get("name", "O'yinchi")
    code = request.args.get("room", "")
    u = get_user(uid, name)
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            for r in STATE["rooms"].values():
                if any(p["id"] == uid for p in r["players"]):
                    room = r
                    break
        room_out = None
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
            room_out = {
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
                "i_voted_for_target": (room.get("phase") == "defense" and my_vote == room.get("defense_target"))
            }

        req_list = []
        if is_general(uid):
            for r_uid in STATE["bonus_requests"][-10:]:
                ru = STATE["users"].get(r_uid, {"id": int(r_uid), "name": f"ID {r_uid}"})
                req_list.append({"id": int(r_uid), "name": ru["name"]})

        return jsonify({
            "ok": True,
            "user": u,
            "is_general": is_general(uid),
            "room": room_out,
            "settings": STATE["settings"],
            "bonus_requests": req_list,
            "stats": {"users": len(STATE["users"]), "rooms": len(STATE["rooms"])}
        })

@app.route("/api/create_room", methods=["POST"])
def api_create_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz {rem} soniyaga bloklangansiz."})
    u = get_user(uid, d.get("name", "O'yinchi"), d.get("username", ""))
    with LOCK:
        code = generate_room_code()
        STATE["rooms"][code] = {
            "code": code,
            "host_id": uid,
            "status": "waiting",
            "players": [{"id": uid, "name": u["name"], "alive": True, "cards": []}],
            "chat": [{"sender": "Tizim", "text": f"{u['name']} xona yaratdi."}]
        }
    return jsonify({"ok": True, "code": code})

@app.route("/api/join_room", methods=["POST"])
def api_join_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("code", "")).strip()
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz {rem} soniyaga bloklangansiz."})
    u = get_user(uid, d.get("name", "O'yinchi"), d.get("username", ""))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            return jsonify({"ok": False, "error": "Bunday kodli xona topilmadi."})
        if room["status"] != "waiting":
            return jsonify({"ok": False, "error": "O'yin allaqachon boshlangan."})
        if not any(p["id"] == uid for p in room["players"]):
            room["players"].append({"id": uid, "name": u["name"], "alive": True, "cards": []})
            room["chat"].append({"sender": "Tizim", "text": f"{u['name']} xonaga qo'shildi!"})
    return jsonify({"ok": True, "code": code})

@app.route("/api/leave_room", methods=["POST"])
def api_leave_room():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("room", ""))
    with LOCK:
        room = STATE["rooms"].get(code)
        if room:
            room["players"] = [p for p in room["players"] if p["id"] != uid]
            if not room["players"]:
                del STATE["rooms"][code]
    return jsonify({"ok": True})

@app.route("/api/start_game", methods=["POST"])
def api_start_game():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("room", ""))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room or room["host_id"] != uid:
            return jsonify({"ok": False, "error": "Faqat xona egasi boshlay oladi."})
        if len(room["players"]) < STATE["settings"]["min_players"]:
            return jsonify({"ok": False, "error": f"Kamida {STATE['settings']['min_players']} kishi kerak."})
        start_game_logic(room)
    return jsonify({"ok": True})

@app.route("/api/open_card", methods=["POST"])
def api_open_card():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("room", ""))
    idx = int(d.get("index", -1))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room or room["phase"] != "reveal":
            return jsonify({"ok": False, "error": "Hozir karta ochish vaqti emas."})
        if room.get("current_turn_uid") != uid:
            return jsonify({"ok": False, "error": "Sizning navbatingiz emas!"})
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
    code = str(d.get("room", ""))
    target = int(d.get("target", 0))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room or room["phase"] != "vote":
            return jsonify({"ok": False, "error": "Ovoz berish vaqti emas."})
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
    code = str(d.get("room", ""))
    retract = bool(d.get("retract", False))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room or room["phase"] != "defense":
            return jsonify({"ok": False, "error": "O'zini oqlash tugagan."})
        if room["votes"].get(str(uid)) != room.get("defense_target"):
            return jsonify({"ok": False, "error": "Siz bu nomzodga ovoz bermagansiz."})
        room["retract_votes"][str(uid)] = retract
        voters = [u for u, t in room["votes"].items() if t == room.get("defense_target")]
        if len(room["retract_votes"]) >= len(voters):
            finish_defense(room)
    return jsonify({"ok": True})

@app.route("/api/chat", methods=["POST"])
def api_chat():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    code = str(d.get("room", ""))
    text = html.escape((d.get("text") or "").strip()[:200])
    if not text:
        return jsonify({"ok": False})
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Bloklangansiz ({rem}s qoldi)."})
    trig, msg = apply_antimat(uid, text)
    if trig:
        return jsonify({"ok": False, "error": msg})
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            return jsonify({"ok": False})
        p = next((x for x in room["players"] if x["id"] == uid), None)
        if not p:
            return jsonify({"ok": False})
        if room["status"] == "playing" and not p["alive"]:
            return jsonify({"ok": False, "error": "Chiqarilgan o'yinchi yoza olmaydi."})
        room["chat"].append({"sender": p["name"], "text": text})
    return jsonify({"ok": True})

@app.route("/api/claim_bonus", methods=["POST"])
def api_claim_bonus():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    u = get_user(uid)
    today = now_uz().strftime("%Y-%m-%d")
    if u.get("last_bonus") == today:
        return jsonify({"ok": False, "error": "Bugungi kunlik bonusni olib bo'lgansiz!"})
    amt = STATE["settings"]["daily_bonus"]
    u["coins"] += amt
    u["last_bonus"] = today
    save_state()
    return jsonify({"ok": True, "message": f"🎉 +{amt} tanga kunlik bonus berildi!"})

@app.route("/api/request_bonus", methods=["POST"])
def api_request_bonus():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    suid = str(uid)
    with LOCK:
        if suid not in STATE["bonus_requests"]:
            STATE["bonus_requests"].append(suid)
            save_state()
    return jsonify({"ok": True, "message": "📩 So'rovingiz admin ro'yxatiga qo'shildi!"})

@app.route("/api/admin_action", methods=["POST"])
def api_admin_action():
    d = request.json or {}
    uid = int(d.get("uid", 0))
    if not is_general(uid):
        return jsonify({"ok": False, "error": "Ruxsat yo'q."})
    act = d.get("act")
    if act == "min_up":
        STATE["settings"]["min_players"] = min(12, STATE["settings"]["min_players"] + 1)
    elif act == "min_dn":
        STATE["settings"]["min_players"] = max(2, STATE["settings"]["min_players"] - 1)
    elif act == "toggle_antimat":
        STATE["settings"]["antimat"] = not STATE["settings"]["antimat"]
    elif act == "daily_up":
        STATE["settings"]["daily_bonus"] = 2 if STATE["settings"]["daily_bonus"] >= 50 else STATE["settings"]["daily_bonus"] + 2
    elif act == "win_up":
        STATE["settings"]["win_coins"] = 20 if STATE["settings"]["win_coins"] >= 200 else STATE["settings"]["win_coins"] + 10
    elif act in ("give_bonus", "take_bonus"):
        target = int(d.get("target", 0))
        amt = int(d.get("amount", 0))
        if target <= 0 or amt <= 0:
            return jsonify({"ok": False, "error": "ID va miqdorni to'g'ri kiriting!"})
        tu = get_user(target)
        if act == "give_bonus":
            tu["coins"] += amt
            if str(target) in STATE["bonus_requests"]:
                STATE["bonus_requests"].remove(str(target))
            save_state()
            return jsonify({"ok": True, "message": f"✅ {target} ga +{amt} tanga berildi!"})
        else:
            tu["coins"] = max(0, tu["coins"] - amt)
            save_state()
            return jsonify({"ok": True, "message": f"✅ {target} dan -{amt} tanga qaytarib olindi!"})
    save_state()
    return jsonify({"ok": True})

# ==========================================
# TELEGRAM BOT (OPEN MENU BUTTON + START)
# ==========================================
def get_app_url():
    if WEBAPP_URL.startswith("https://"):
        return f"{WEBAPP_URL}/webapp"
    return ""

def setup_menu_button():
    url = get_app_url()
    if not url:
        return
    try:
        bot.set_chat_menu_button(
            menu_button=types.MenuButtonWebApp(type="web_app", text="Open", web_app=types.WebAppInfo(url=url))
        )
    except Exception:
        pass

@bot.message_handler(commands=["start"])
def cmd_start(message):
    uid = message.from_user.id
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    url = get_app_url()
    kb = types.InlineKeyboardMarkup()
    if url:
        kb.add(types.InlineKeyboardButton("📱 Open (O'yinni ochish)", web_app=types.WebAppInfo(url=url)))
    bot.send_message(
        uid,
        f"☢️ <b>BUNKER Mini Ilova</b>ga xush kelibsiz, <b>{html.escape(u['name'])}</b>!\n\n"
        "Xona yaratish, o'yinni boshlash va o'ynash uchun pastdagi <b>Open</b> tugmasini bosing 👇",
        reply_markup=kb
    )

def run_bot():
    setup_menu_button()
    bot.infinity_polling(timeout=30, long_polling_timeout=20)

if __name__ == "__main__":
    if BOT_TOKEN:
        threading.Thread(target=run_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)
