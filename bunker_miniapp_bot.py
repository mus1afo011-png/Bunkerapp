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
BOT_TOKEN = os.environ.get("BOT_TOKEN", "BU_YERGA_YANGI_BOT_TOKEN_YOZING")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").rstrip("/")
GENERAL_ADMIN_ID = int(os.environ.get("GENERAL_ADMIN_ID", "0"))
PORT = int(os.environ.get("PORT", 10000))

UZ_TZ = timezone(timedelta(hours=5))

def now_uz():
    return datetime.now(UZ_TZ)

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
app = Flask(__name__)

# ==========================================
# MA'LUMOTLAR BAZASI (XOTIRADA + FAYLDA)
# ==========================================
DATA_FILE = "bunker_test_state.json"
LOCK = threading.RLock()

DEFAULT_SETTINGS = {
    "min_players": 2,          # Sinov uchun 2 kishi (keyin 4 qilasiz)
    "turn_seconds": 45,        # Karta ochish vaqti
    "vote_seconds": 45,        # Ovoz berish vaqti
    "defense_seconds": 25,     # O'zini oqlash vaqti
    "daily_bonus": 5,          # Kunlik bonus tanga
    "win_coins": 50,           # G'alaba tangasi
    "antimat": True,           # Antimat yoqilgan
    "mute_minutes": 2,         # 3-so'kinishda blok daqiqasi
    "autoban_hours": 1         # 3 marta 2-min blokdan keyin 1 soat
}

STATE = {
    "users": {},               # uid_str -> dict
    "rooms": {},               # code -> dict
    "settings": dict(DEFAULT_SETTINGS),
    "bonus_requests": [],      # [uid_str, ...]
    "admin_steps": {}          # uid_str -> dict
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
            if name:
                STATE["users"][suid]["name"] = name
            if username is not None:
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
        return True, f"🚫 Qayta so'kinganingiz uchun yana +{STATE['settings']['mute_minutes']} daqiqa qo'shildi (Jami: ~{rem} daq, {u['short_bans']}/3)."

    u["warns"] = u.get("warns", 0) + 1
    if u["warns"] < 3:
        save_state()
        return True, f"⚠️ Ogohlantirish ({u['warns']}/3): Iltimos, odob saqlang! 3-martada 2 daqiqa blok beriladi."
    else:
        u["warns"] = 0
        u["short_bans"] = 1
        u["ban_until"] = now_ts + mute_sec
        save_state()
        return True, f"🚫 Qoidani 3 marta buzganingiz uchun {STATE['settings']['mute_minutes']} daqiqaga bloklandingiz! (1/3)"

# ==========================================
# O'YIN MANTIQI (MINI APP UCHUN)
# ==========================================
def generate_room_code():
    while True:
        code = str(random.randint(1000, 9999))
        if code not in STATE["rooms"]:
            return code

def create_player_cards():
    cards = []
    for cat, items in CARDS_POOL.items():
        cards.append({
            "cat": cat,
            "val": random.choice(items),
            "open": False
        })
    return cards

def start_game_logic(room):
    sc = random.choice(SCENARIOS)
    room["status"] = "playing"
    room["phase"] = "reveal"   # reveal | vote | defense | ended
    room["round"] = 1
    room["scenario"] = sc
    room["turn_index"] = 0
    room["opened_this_round"] = []
    room["votes"] = {}         # voter_uid -> target_uid
    room["defense_target"] = None
    room["retract_votes"] = {} # voter_uid -> True/False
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
    unopened_players = [uid for uid in alive_ids if uid not in room["opened_this_round"]]
    if not unopened_players:
        # Hamma 1 tadan karta ochdi -> Ovoz berish bosqichi
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        room["chat"].append({"sender": "Tizim", "text": f"🗳️ {room['round']}-raund muhokama va ovoz berish boshlandi!"})
    else:
        room["current_turn_uid"] = unopened_players[0]
        room["phase_deadline"] = time.time() + STATE["settings"]["turn_seconds"]

def evaluate_votes(room):
    alive_ids = [p["id"] for p in room["players"] if p["alive"]]
    counts = {uid: 0 for uid in alive_ids}
    for v_uid, t_uid in room["votes"].items():
        if int(t_uid) in counts:
            counts[int(t_uid)] += 1
    if not counts or max(counts.values()) == 0:
        room["chat"].append({"sender": "Tizim", "text": "🤷 Hech kim ovoz bermadi. Keyingi raundga o'tilmoqda."})
        next_round(room)
        return
    top_uid = max(counts, key=lambda k: counts[k])
    room["phase"] = "defense"
    room["defense_target"] = top_uid
    room["retract_votes"] = {}
    room["phase_deadline"] = time.time() + STATE["settings"]["defense_seconds"]
    target_name = next((p["name"] for p in room["players"] if p["id"] == top_uid), "O'yinchi")
    room["chat"].append({"sender": "Tizim", "text": f"⚖️ Eng ko'p ovoz: {target_name} ({counts[top_uid]} ovoz). O'zini oqlash uchun {STATE['settings']['defense_seconds']}s!"})

def finish_defense(room):
    target_uid = room["defense_target"]
    alive_ids = [p["id"] for p in room["players"] if p["alive"]]
    # Qaytarib olingan ovozlarni ayirish
    final_votes = {}
    for v_uid, t_uid in room["votes"].items():
        if room["retract_votes"].get(str(v_uid)) is True:
            continue
        t_int = int(t_uid)
        if t_int in alive_ids:
            final_votes[t_int] = final_votes.get(t_int, 0) + 1

    if not final_votes or max(final_votes.values()) == 0:
        room["chat"].append({"sender": "Tizim", "text": "🔄 Ovozlar qaytarib olindi! Qayta ovoz berish boshlanmoqda."})
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        return

    new_top = max(final_votes, key=lambda k: final_votes[k])
    top_val = final_votes[new_top]
    ties = [u for u, c in final_votes.items() if c == top_val]

    if len(ties) > 1 or new_top != target_uid:
        room["chat"].append({"sender": "Tizim", "text": "🔄 Ovozlar o'zgardi! Qayta ovoz berish boshlanmoqda."})
        room["phase"] = "vote"
        room["votes"] = {}
        room["phase_deadline"] = time.time() + STATE["settings"]["vote_seconds"]
        return

    # Nomzod bunkerdan chiqariladi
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
    room["chat"].append({"sender": "Tizim", "text": f"🎬 {room['round']}-raund boshlandi! Istalgan bitta kartangizni oching."})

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
    room["chat"].append({"sender": "Tizim", "text": f"🏆 O'yin tugadi! Bunkerda qolganlar: {win_names} (+{reward} tanga)"})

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
                                room["chat"].append({"sender": "Tizim", "text": f"⏰ {p['name']} vaqti tugadi, avtomatik ochildi: {chosen['cat']} — {chosen['val']}"})
                            room["opened_this_round"].append(cur_uid)
                            break
                    advance_turn_or_vote(room)
                elif room["phase"] == "vote":
                    evaluate_votes(room)
                elif room["phase"] == "defense":
                    finish_defense(room)

threading.Thread(target=background_ticker, daemon=True).start()

# ==========================================
# MINI APP (HTML + CSS + JS)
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
    --bg: #0f172a; --card: #1e293b; --accent: #f59e0b;
    --green: #10b981; --red: #ef4444; --text: #f8fafc; --muted: #94a3b8;
  }
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 12px; padding-bottom: 80px; }
  .header { background: var(--card); border-radius: 14px; padding: 12px; margin-bottom: 12px; border: 1px solid #334155; }
  .row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .badge { background: #334155; padding: 4px 10px; border-radius: 20px; font-size: 12px; font-weight: 600; }
  .timer { background: var(--accent); color: #000; font-weight: 800; padding: 4px 12px; border-radius: 20px; }
  .scenario { font-size: 13px; color: #cbd5e1; margin-top: 8px; line-height: 1.4; }
  .section-title { font-size: 14px; font-weight: 700; color: var(--accent); margin: 14px 0 8px; text-transform: uppercase; letter-spacing: 0.5px; }
  .player-card { background: var(--card); border-radius: 12px; padding: 10px; margin-bottom: 8px; border-left: 4px solid var(--green); }
  .player-card.dead { opacity: 0.55; border-left-color: var(--red); }
  .player-card.turn { border: 1px solid var(--accent); box-shadow: 0 0 10px rgba(245,158,11,0.25); }
  .p-name { font-weight: 700; font-size: 15px; display: flex; justify-content: space-between; }
  .chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 6px; }
  .chip { background: #0f172a; border: 1px solid #334155; padding: 4px 8px; border-radius: 8px; font-size: 12px; }
  .my-cards { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .m-card { background: var(--card); border: 1px solid #475569; border-radius: 10px; padding: 10px; text-align: left; color: var(--text); cursor: pointer; }
  .m-card.open { border-color: var(--green); background: rgba(16,185,129,0.12); }
  .m-card:disabled { opacity: 0.6; cursor: not-allowed; }
  .m-cat { font-size: 11px; color: var(--muted); }
  .m-val { font-size: 13px; font-weight: 700; margin-top: 3px; }
  .btn { width: 100%; padding: 12px; border: none; border-radius: 10px; font-weight: 700; font-size: 14px; cursor: pointer; margin-top: 6px; }
  .btn-primary { background: var(--accent); color: #000; }
  .btn-danger { background: var(--red); color: #fff; }
  .btn-success { background: var(--green); color: #000; }
  .chat-box { background: var(--card); border-radius: 12px; padding: 10px; max-height: 180px; overflow-y: auto; font-size: 13px; }
  .chat-msg { margin-bottom: 6px; line-height: 1.35; }
  .chat-input { display: flex; gap: 6px; margin-top: 8px; }
  .chat-input input { flex: 1; padding: 10px; border-radius: 10px; border: 1px solid #334155; background: #0f172a; color: #fff; }
  .chat-input button { padding: 0 16px; border-radius: 10px; border: none; background: var(--accent); font-weight: 700; }
  .alert-box { background: rgba(245,158,11,0.15); border: 1px solid var(--accent); padding: 10px; border-radius: 10px; margin-bottom: 10px; font-size: 13px; }
</style>
</head>
<body>
<div id="app">Yuklanmoqda...</div>

<script>
const tg = window.Telegram.WebApp;
tg.expand();

const urlParams = new URLSearchParams(window.location.search);
const ROOM_CODE = urlParams.get("room") || "";
const UID = (tg.initDataUnsafe && tg.initDataUnsafe.user) ? tg.initDataUnsafe.user.id : Number(urlParams.get("uid") || 0);

let lastState = null;

async function api(path, body = null) {
  const opts = body ? {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({...body, room: ROOM_CODE, uid: UID})
  } : {};
  const res = await fetch(path + (body ? "" : `?room=${ROOM_CODE}&uid=${UID}`), opts);
  return await res.json();
}

async function openCard(idx) {
  const r = await api("/api/open_card", {index: idx});
  if (!r.ok) tg.showAlert(r.error || "Xatolik");
  fetchState();
}

async function castVote(targetId) {
  const r = await api("/api/vote", {target: targetId});
  if (!r.ok) tg.showAlert(r.error || "Xatolik");
  fetchState();
}

async function retractVote(choice) {
  const r = await api("/api/retract", {retract: choice});
  if (!r.ok) tg.showAlert(r.error || "Xatolik");
  fetchState();
}

async function startGame() {
  const r = await api("/api/start_game", {});
  if (!r.ok) tg.showAlert(r.error || "Xatolik");
  fetchState();
}

async function sendChat() {
  const inp = document.getElementById("chatInp");
  if (!inp || !inp.value.trim()) return;
  const txt = inp.value.trim();
  inp.value = "";
  const r = await api("/api/chat", {text: txt});
  if (!r.ok && r.error) tg.showAlert(r.error);
  fetchState();
}

function render(data) {
  const el = document.getElementById("app");
  if (!data.ok) {
    el.innerHTML = `<div class="header"><h3>❌ Xona topilmadi</h3><p>${data.error || ""}</p></div>`;
    return;
  }
  const r = data.room;
  const me = r.players.find(p => p.id === UID);
  const amAlive = me ? me.alive : false;
  const isHost = r.host_id === UID;

  let phaseText = "Kutish xonasi";
  if (r.status === "playing") {
    if (r.phase === "reveal") phaseText = `${r.round}-raund • Karta ochish`;
    if (r.phase === "vote") phaseText = `${r.round}-raund • Ovoz berish`;
    if (r.phase === "defense") phaseText = `${r.round}-raund • O'zini oqlash`;
  } else if (r.status === "ended") {
    phaseText = "O'yin yakunlandi";
  }

  let html = `
    <div class="header">
      <div class="row">
        <span class="badge">🏠 Xona: ${r.code}</span>
        <span class="badge">${phaseText}</span>
        ${r.status === "playing" ? `<span class="timer">⏳ ${r.time_left}s</span>` : ""}
      </div>
      ${r.scenario ? `<div class="scenario"><b>🌪️ ${r.scenario.title}:</b> ${r.scenario.bunker}</div>` : ""}
    </div>
  `;

  if (r.status === "waiting") {
    html += `<div class="alert-box">O'yinchilar yig'ilmoqda (${r.players.length} kishi). Xona kodi: <b>${r.code}</b></div>`;
    if (isHost) {
      html += `<button class="btn btn-primary" onclick="startGame()">🚀 O'yinni boshlash</button>`;
    }
  }

  if (r.status === "playing" && r.phase === "reveal") {
    const turnP = r.players.find(p => p.id === r.current_turn_uid);
    if (r.current_turn_uid === UID) {
      html += `<div class="alert-box">🟢 <b>SIZNING NAVBATINGIZ!</b> Pastdagi yopiq kartalaringizdan istalgan bittasini bosing.</div>`;
    } else if (turnP) {
      html += `<div class="alert-box">⏳ Hozir <b>${turnP.name}</b> karta tanlamoqda...</div>`;
    }
  }

  if (r.status === "playing" && r.phase === "vote" && amAlive) {
    html += `<div class="section-title">🗳️ Kimni bunkerdan chiqaramiz?</div>`;
    r.players.filter(p => p.alive && p.id !== UID).forEach(p => {
      const voted = r.my_vote === p.id;
      html += `<button class="btn ${voted ? 'btn-danger' : 'btn-primary'}" onclick="castVote(${p.id})">
        ${voted ? '✅ Ovoz berildi: ' : '👉 '} ${p.name}
      </button>`;
    });
  }

  if (r.status === "playing" && r.phase === "defense") {
    const defP = r.players.find(p => p.id === r.defense_target);
    html += `<div class="alert-box">⚖️ <b>${defP ? defP.name : ''}</b> o'zini oqlamoqda! Ovoz berganlar fikrini o'zgartirishi mumkin:</div>`;
    if (r.i_voted_for_target) {
      html += `
        <div class="row">
          <button class="btn btn-success" onclick="retractVote(true)">🔄 Ovozni qaytarib olish</button>
          <button class="btn btn-danger" onclick="retractVote(false)">✊ Ovozda qolish</button>
        </div>
      `;
    }
  }

  html += `<div class="section-title">👥 O'yinchilar (${r.players.length})</div>`;
  r.players.forEach(p => {
    const isTurn = r.status === "playing" && r.phase === "reveal" && r.current_turn_uid === p.id;
    const openCards = p.cards ? p.cards.filter(c => c.open) : [];
    html += `
      <div class="player-card ${p.alive ? '' : 'dead'} ${isTurn ? 'turn' : ''}">
        <div class="p-name">
          <span>${p.alive ? '🟢' : '💀'} ${p.name} ${p.id === UID ? '(Siz)' : ''}</span>
          <span>${isTurn ? '⏳ Navbatda' : (p.alive ? '' : 'Chiqarilgan')}</span>
        </div>
        <div class="chips">
          ${openCards.length ? openCards.map(c => `<span class="chip"><b>${c.cat}:</b> ${c.val}</span>`).join('') : '<span class="chip" style="color:#64748b">Hali karta ochilmagan</span>'}
        </div>
      </div>
    `;
  });

  if (me && me.cards && me.cards.length) {
    const canOpen = r.status === "playing" && r.phase === "reveal" && r.current_turn_uid === UID && amAlive;
    html += `<div class="section-title">🃏 Mening kartalarim ${canOpen ? '(Bittasini tanlang)' : ''}</div><div class="my-cards">`;
    me.cards.forEach((c, idx) => {
      html += `
        <button class="m-card ${c.open ? 'open' : ''}" ${(!canOpen || c.open) ? 'disabled' : ''} onclick="openCard(${idx})">
          <div class="m-cat">${c.open ? '✅ Ochilgan' : '🔒 Yopiq'} • ${c.cat}</div>
          <div class="m-val">${c.val}</div>
        </button>
      `;
    });
    html += `</div>`;
  }

  html += `<div class="section-title">💬 Xona chati ${!amAlive && r.status === 'playing' ? '(Kuzatuvchi rejimi — yozish yopiq)' : ''}</div>`;
  html += `<div class="chat-box" id="chatBox">`;
  (r.chat || []).slice(-25).forEach(m => {
    html += `<div class="chat-msg"><b>${m.sender}:</b> ${m.text}</div>`;
  });
  html += `</div>`;
  if (amAlive || r.status !== "playing") {
    html += `
      <div class="chat-input">
        <input id="chatInp" placeholder="Xabar yozing..." onkeydown="if(event.key==='Enter') sendChat()">
        <button onclick="sendChat()">➤</button>
      </div>
    `;
  }

  const activeInput = document.activeElement && document.activeElement.id === "chatInp";
  const typedVal = activeInput ? document.activeElement.value : "";
  el.innerHTML = html;
  if (activeInput) {
    const newInp = document.getElementById("chatInp");
    if (newInp) { newInp.value = typedVal; newInp.focus(); }
  }
  const cb = document.getElementById("chatBox");
  if (cb) cb.scrollTop = cb.scrollHeight;
}

async function fetchState() {
  try {
    const data = await api("/api/room_state");
    render(data);
  } catch (e) {}
}

fetchState();
setInterval(fetchState, 2000);
</script>
</body>
</html>
"""

# ==========================================
# FLASK API ENDPOINTLARI
# ==========================================
@app.route("/")
def health():
    return "BUNKER MINI-APP SERVER ISHLAYAPTI!", 200

@app.route("/webapp")
def webapp_page():
    return render_template_string(MINIAPP_HTML)

@app.route("/api/room_state")
def api_room_state():
    code = request.args.get("room", "")
    uid = int(request.args.get("uid", 0))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            return jsonify({"ok": False, "error": "Xona mavjud emas yoki yopilgan."})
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
        return jsonify({
            "ok": True,
            "room": {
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
        })

@app.route("/api/start_game", methods=["POST"])
def api_start_game():
    d = request.json or {}
    code = d.get("room", "")
    uid = int(d.get("uid", 0))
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
    code = d.get("room", "")
    uid = int(d.get("uid", 0))
    idx = int(d.get("index", -1))
    with LOCK:
        room = STATE["rooms"].get(code)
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
    code = d.get("room", "")
    uid = int(d.get("uid", 0))
    target = int(d.get("target", 0))
    with LOCK:
        room = STATE["rooms"].get(code)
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
    code = d.get("room", "")
    uid = int(d.get("uid", 0))
    retract = bool(d.get("retract", False))
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room or room["phase"] != "defense":
            return jsonify({"ok": False, "error": "O'zini oqlash bosqichi tugagan."})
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
    code = d.get("room", "")
    uid = int(d.get("uid", 0))
    text = html.escape((d.get("text") or "").strip()[:200])
    if not text:
        return jsonify({"ok": False})
    banned, rem = check_ban(uid)
    if banned:
        return jsonify({"ok": False, "error": f"Siz bloklangansiz ({rem} soniya qoldi)."})
    triggered, warn_msg = apply_antimat(uid, text)
    if triggered:
        return jsonify({"ok": False, "error": warn_msg})
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            return jsonify({"ok": False})
        p = next((x for x in room["players"] if x["id"] == uid), None)
        if not p:
            return jsonify({"ok": False})
        if room["status"] == "playing" and not p["alive"]:
            return jsonify({"ok": False, "error": "O'yindan chiqqanlar chatga yoza olmaydi."})
        room["chat"].append({"sender": p["name"], "text": text})
        return jsonify({"ok": True})

# ==========================================
# TELEGRAM BOT MENYULARI VA HANDLERLAR
# ==========================================
def main_menu(uid):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add("🎮 Xona yaratish", "🔑 Kod bilan kirish")
    kb.add("👤 Profil", "🎁 Kunlik bonus")
    kb.add("👨‍💻 Adminga yozish")
    if is_general(uid):
        kb.add("👑 GENERAL boshqaruv")
    return kb

def room_webapp_markup(code, uid):
    kb = types.InlineKeyboardMarkup()
    if WEBAPP_URL.startswith("https://"):
        url = f"{WEBAPP_URL}/webapp?room={code}&uid={uid}"
        kb.add(types.InlineKeyboardButton("📱 O'yinni ochish (Mini Ilova)", web_app=types.WebAppInfo(url=url)))
    kb.add(types.InlineKeyboardButton("🚪 Xonadan chiqish", callback_data=f"leave_{code}"))
    return kb

@bot.message_handler(commands=["start", "id"])
def cmd_start(message):
    uid = message.from_user.id
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    if message.text.startswith("/id"):
        bot.send_message(uid, f"🆔 Sizning ID raqamingiz: <code>{uid}</code>")
        return
    txt = (
        f"👋 Salom, <b>{html.escape(u['name'])}</b>!

"
        f"🎮 <b>BUNKER (Mini Ilova sinov versiyasi)</b>ga xush kelibsiz.
"
        f"Xona yarating yoki do'stingizning 4 xonali kodi bilan kiring!"
    )
    if not WEBAPP_URL.startswith("https://"):
        txt += "

⚠️ <i>Eslatma: Render muhitida WEBAPP_URL o'rnatilmagan.</i>"
    bot.send_message(uid, txt, reply_markup=main_menu(uid))

@bot.message_handler(func=lambda m: m.text == "🎮 Xona yaratish")
def handle_create_room(message):
    uid = message.from_user.id
    banned, rem = check_ban(uid)
    if banned:
        bot.send_message(uid, f"🚫 Siz {rem} soniyaga bloklangansiz.")
        return
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    with LOCK:
        code = generate_room_code()
        STATE["rooms"][code] = {
            "code": code,
            "host_id": uid,
            "status": "waiting",
            "players": [{"id": uid, "name": u["name"], "alive": True, "cards": []}],
            "chat": [{"sender": "Tizim", "text": f"{u['name']} xona yaratdi."}]
        }
    bot.send_message(
        uid,
        f"✅ <b>Yangi xona ochildi!</b>
🔑 Xona kodi: <code>{code}</code>

"
        f"Do'stlaringizga shu kodni yuboring va pastdagi tugma orqali Mini Ilovaga kiring:",
        reply_markup=room_webapp_markup(code, uid)
    )

@bot.message_handler(func=lambda m: m.text == "🔑 Kod bilan kirish")
def handle_join_prompt(message):
    uid = message.from_user.id
    msg = bot.send_message(uid, "🔑 4 xonali xona kodini yozing:")
    bot.register_next_step_handler(msg, process_join_code)

def process_join_code(message):
    uid = message.from_user.id
    if not message.text or message.text in ["🎮 Xona yaratish", "🔑 Kod bilan kirish", "👤 Profil", "🎁 Kunlik bonus", "👨‍💻 Adminga yozish", "👑 GENERAL boshqaruv"]:
        return
    code = message.text.strip()
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    with LOCK:
        room = STATE["rooms"].get(code)
        if not room:
            bot.send_message(uid, "❌ Bunday kodli xona topilmadi.", reply_markup=main_menu(uid))
            return
        if room["status"] != "waiting":
            bot.send_message(uid, "⚠️ Bu xonada o'yin allaqachon boshlangan.", reply_markup=main_menu(uid))
            return
        if not any(p["id"] == uid for p in room["players"]):
            room["players"].append({"id": uid, "name": u["name"], "alive": True, "cards": []})
            room["chat"].append({"sender": "Tizim", "text": f"{u['name']} xonaga qo'shildi!"})
    bot.send_message(
        uid,
        f"✅ <b>{code}</b>-xonaga qo'shildingiz! O'yinga kirish uchun tugmani bosing:",
        reply_markup=room_webapp_markup(code, uid)
    )

@bot.message_handler(func=lambda m: m.text == "👤 Profil")
def handle_profile(message):
    uid = message.from_user.id
    u = get_user(uid, message.from_user.first_name, message.from_user.username)
    bal = "♾️ Cheksiz" if is_general(uid) else f"{u['coins']} tanga"
    txt = (
        f"👤 <b>Shaxsiy profil</b>

"
        f"🆔 ID: <code>{uid}</code> <i>(nusxalash uchun bosing)</i>
"
        f"📛 Ism: <b>{html.escape(u['name'])}</b>
"
        f"🪙 Balans: <b>{bal}</b>
"
        f"🏆 G'alabalar: <b>{u['wins']}</b> / {u['games']} o'yin"
    )
    bot.send_message(uid, txt, reply_markup=main_menu(uid))

@bot.message_handler(func=lambda m: m.text == "🎁 Kunlik bonus")
def handle_daily_bonus(message):
    uid = message.from_user.id
    u = get_user(uid)
    today = now_uz().strftime("%Y-%m-%d")
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("📩 Admindan bonus so'rash", callback_data="req_bonus"))
    if u.get("last_bonus") == today:
        bot.send_message(uid, "⏳ Bugungi kunlik bonusni olib bo'lgansiz. Ertaga yana urinib ko'ring!", reply_markup=kb)
        return
    amt = STATE["settings"]["daily_bonus"]
    u["coins"] += amt
    u["last_bonus"] = today
    save_state()
    bot.send_message(uid, f"🎉 Tabriklaymiz! Sizga <b>+{amt} tanga</b> kunlik bonus berildi!", reply_markup=kb)

@bot.message_handler(func=lambda m: m.text == "👨‍💻 Adminga yozish")
def handle_support_prompt(message):
    uid = message.from_user.id
    msg = bot.send_message(uid, "✍️ Adminga yubormoqchi bo'lgan xabaringizni yozing:")
    bot.register_next_step_handler(msg, process_support_msg)

def process_support_msg(message):
    uid = message.from_user.id
    if not message.text:
        return
    u = get_user(uid)
    if GENERAL_ADMIN_ID:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("✍️ Javob berish", callback_data=f"reply_user_{uid}"))
        bot.send_message(
            GENERAL_ADMIN_ID,
            f"📩 <b>Yangi murojaat!</b>
👤 Kimdan: <b>{html.escape(u['name'])}</b> (<code>{uid}</code>)

💬 Xabar:
{html.escape(message.text)}",
            reply_markup=kb
        )
    bot.send_message(uid, "✅ Xabaringiz adminga yuborildi!", reply_markup=main_menu(uid))

# ==========================================
# GENERAL ADMIN PANEL (5 BO'LIM + TUGMALI BONUS)
# ==========================================
def general_panel_markup():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🎮 O'yin boshqaruvi", callback_data="adm_game"),
        types.InlineKeyboardButton("⚙️ Umumiy sozlamalar", callback_data="adm_settings")
    )
    kb.add(
        types.InlineKeyboardButton("👥 Foydalanuvchilar", callback_data="adm_users"),
        types.InlineKeyboardButton("🎁 Iqtisodiyot / Bonus", callback_data="adm_econ")
    )
    kb.add(types.InlineKeyboardButton("🛠️ Tizim va Holat", callback_data="adm_sys"))
    return kb

@bot.message_handler(func=lambda m: m.text == "👑 GENERAL boshqaruv" and is_general(m.from_user.id))
def handle_general_menu(message):
    bot.send_message(
        message.from_user.id,
        "👑 <b>GENERAL boshqaruv markazi</b>
Kerakli bo'limni tanlang:",
        reply_markup=general_panel_markup()
    )

@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    uid = call.from_user.id
    data = call.data

    if data.startswith("leave_"):
        code = data.split("_", 1)[1]
        with LOCK:
            room = STATE["rooms"].get(code)
            if room:
                room["players"] = [p for p in room["players"] if p["id"] != uid]
                if not room["players"]:
                    del STATE["rooms"][code]
        bot.answer_callback_query(call.id, "Xonadan chiqdingiz")
        try:
            bot.edit_message_text("🚪 Siz xonadan chiqdingiz.", uid, call.message.message_id)
        except Exception:
            pass
        return

    if data == "req_bonus":
        suid = str(uid)
        with LOCK:
            if suid not in STATE["bonus_requests"]:
                STATE["bonus_requests"].append(suid)
                save_state()
        bot.answer_callback_query(call.id, "So'rovingiz adminga yuborildi!", show_alert=True)
        if GENERAL_ADMIN_ID:
            u = get_user(uid)
            bot.send_message(GENERAL_ADMIN_ID, f"🙋‍♂️ <b>{html.escape(u['name'])}</b> (<code>{uid}</code>) bonus so'radi!")
        return

    if not is_general(uid):
        bot.answer_callback_query(call.id, "Menyu yangilandi. /start bosing.")
        return

    # Admin javob berish
    if data.startswith("reply_user_"):
        target_id = int(data.split("_")[-1])
        bot.answer_callback_query(call.id)
        msg = bot.send_message(uid, f"✍️ <code>{target_id}</code> foydalanuvchiga javob yozing:")
        bot.register_next_step_handler(msg, lambda m: send_admin_reply(m, target_id))
        return

    # 5 bo'lim navigatsiyasi (edit_message_text bilan)
    if data == "adm_back":
        bot.edit_message_text("👑 <b>GENERAL boshqaruv markazi</b>
Kerakli bo'limni tanlang:", uid, call.message.message_id, reply_markup=general_panel_markup())
        return

    if data == "adm_game":
        s = STATE["settings"]
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(f"Min o'yinchi: {s['min_players']} ➕", callback_data="set_min_up"),
            types.InlineKeyboardButton(f"Min o'yinchi: {s['min_players']} ➖", callback_data="set_min_dn")
        )
        kb.add(
            types.InlineKeyboardButton(f"Karta vaqti: {s['turn_seconds']}s (+15)", callback_data="set_turn_up"),
            types.InlineKeyboardButton(f"Ovoz vaqti: {s['vote_seconds']}s (+15)", callback_data="set_vote_up")
        )
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_back"))
        bot.edit_message_text("🎮 <b>O'yin boshqaruvi</b>
Parametrlarni tugma bilan o'zgartiring:", uid, call.message.message_id, reply_markup=kb)
        return

    if data == "adm_settings":
        s = STATE["settings"]
        am_status = "✅ Yoqilgan" if s["antimat"] else "❌ O'chirilgan"
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(types.InlineKeyboardButton(f"Antimat filtri: {am_status}", callback_data="toggle_antimat"))
        kb.add(types.InlineKeyboardButton(f"3-so'kinish bloki: {s['mute_minutes']} daqiqa (+1)", callback_data="set_mute_up"))
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_back"))
        bot.edit_message_text("⚙️ <b>Umumiy sozlamalar</b>", uid, call.message.message_id, reply_markup=kb)
        return

    if data == "adm_users":
        total = len(STATE["users"])
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_back"))
        bot.edit_message_text(f"👥 <b>Foydalanuvchilar</b>

Jami ro'yxatdan o'tganlar: <b>{total}</b> nafar", uid, call.message.message_id, reply_markup=kb)
        return

    if data == "adm_sys":
        active_rooms = len(STATE["rooms"])
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_back"))
        bot.edit_message_text(f"🛠️ <b>Tizim holati</b>

Faol xonalar: <b>{active_rooms}</b> ta
Server vaqti (UZ): <b>{now_uz().strftime('%H:%M:%S')}</b>", uid, call.message.message_id, reply_markup=kb)
        return

    if data == "adm_econ":
        s = STATE["settings"]
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("➕ Bonus berish", callback_data="bon_give"),
            types.InlineKeyboardButton("➖ Qaytarib olish", callback_data="bon_take")
        )
        kb.add(
            types.InlineKeyboardButton(f"Kunlik bonus: {s['daily_bonus']} (+1)", callback_data="set_daily_up"),
            types.InlineKeyboardButton(f"G'alaba: {s['win_coins']} (+10)", callback_data="set_win_up")
        )
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_back"))
        bot.edit_message_text("🎁 <b>Iqtisodiyot va Bonus boshqaruvi</b>", uid, call.message.message_id, reply_markup=kb)
        return

    # Sozlamalarni tezkor o'zgartirish
    if data == "toggle_antimat":
        STATE["settings"]["antimat"] = not STATE["settings"]["antimat"]
        save_state()
        call.data = "adm_settings"
        handle_callbacks(call)
        return
    if data == "set_min_up":
        STATE["settings"]["min_players"] = min(12, STATE["settings"]["min_players"] + 1)
        save_state(); call.data = "adm_game"; handle_callbacks(call); return
    if data == "set_min_dn":
        STATE["settings"]["min_players"] = max(2, STATE["settings"]["min_players"] - 1)
        save_state(); call.data = "adm_game"; handle_callbacks(call); return
    if data == "set_turn_up":
        STATE["settings"]["turn_seconds"] = 30 if STATE["settings"]["turn_seconds"] >= 90 else STATE["settings"]["turn_seconds"] + 15
        save_state(); call.data = "adm_game"; handle_callbacks(call); return
    if data == "set_vote_up":
        STATE["settings"]["vote_seconds"] = 30 if STATE["settings"]["vote_seconds"] >= 90 else STATE["settings"]["vote_seconds"] + 15
        save_state(); call.data = "adm_game"; handle_callbacks(call); return
    if data == "set_mute_up":
        STATE["settings"]["mute_minutes"] = 1 if STATE["settings"]["mute_minutes"] >= 10 else STATE["settings"]["mute_minutes"] + 1
        save_state(); call.data = "adm_settings"; handle_callbacks(call); return
    if data == "set_daily_up":
        STATE["settings"]["daily_bonus"] = 2 if STATE["settings"]["daily_bonus"] >= 50 else STATE["settings"]["daily_bonus"] + 2
        save_state(); call.data = "adm_econ"; handle_callbacks(call); return
    if data == "set_win_up":
        STATE["settings"]["win_coins"] = 20 if STATE["settings"]["win_coins"] >= 200 else STATE["settings"]["win_coins"] + 10
        save_state(); call.data = "adm_econ"; handle_callbacks(call); return

    # Tugmali Bonus berish / qaytarib olish
    if data in ("bon_give", "bon_take"):
        action = "give" if data == "bon_give" else "take"
        kb = types.InlineKeyboardMarkup(row_width=1)
        for req_uid in STATE["bonus_requests"][-8:]:
            ru = STATE["users"].get(req_uid, {"name": f"ID {req_uid}"})
            kb.add(types.InlineKeyboardButton(f"🙋‍♂️ {ru['name']} ({req_uid})", callback_data=f"bonuser_{action}_{req_uid}"))
        kb.add(types.InlineKeyboardButton("⌨️ Boshqa ID yozish", callback_data=f"bonid_{action}"))
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_econ"))
        title = "➕ <b>Bonus berish</b>" if action == "give" else "➖ <b>Bonusni qaytarib olish</b>"
        bot.edit_message_text(f"{title}

Bonus so'raganlardan tanlang yoki ID kiriting:", uid, call.message.message_id, reply_markup=kb)
        return

    if data.startswith("bonid_"):
        action = data.split("_")[1]
        bot.answer_callback_query(call.id)
        msg = bot.send_message(uid, "🆔 Foydalanuvchi ID raqamini yozing:")
        bot.register_next_step_handler(msg, lambda m: process_bonus_manual_id(m, action))
        return

    if data.startswith("bonuser_"):
        _, action, target_suid = data.split("_")
        kb = types.InlineKeyboardMarkup(row_width=3)
        for amt in [5, 10, 25, 50, 100, 500]:
            kb.add(types.InlineKeyboardButton(f"{amt} tanga", callback_data=f"bonexec_{action}_{target_suid}_{amt}"))
        kb.add(types.InlineKeyboardButton("⬅️ Orqaga", callback_data="adm_econ"))
        bot.edit_message_text(f"🪙 Foydalanuvchi: <code>{target_suid}</code>
Miqdorni tanlang:", uid, call.message.message_id, reply_markup=kb)
        return

    if data.startswith("bonexec_"):
        _, action, target_suid, amt_str = data.split("_")
        amt = int(amt_str)
        target_id = int(target_suid)
        tu = get_user(target_id)
        if action == "give":
            tu["coins"] += amt
            if target_suid in STATE["bonus_requests"]:
                STATE["bonus_requests"].remove(target_suid)
            note = f"🎉 Sizga admin tomonidan <b>+{amt} tanga</b> berildi!"
        else:
            tu["coins"] = max(0, tu["coins"] - amt)
            note = f"⚠️ Admin tomonidan hisobingizdan <b>-{amt} tanga</b> qaytarib olindi."
        save_state()
        try:
            bot.send_message(target_id, note)
        except Exception:
            pass
        bot.answer_callback_query(call.id, "Bajarildi!", show_alert=True)
        bot.edit_message_text(f"✅ Amal bajarildi! Foydalanuvchi <code>{target_id}</code> balansi: <b>{tu['coins']} tanga</b>.", uid, call.message.message_id, reply_markup=general_panel_markup())
        return

def process_bonus_manual_id(message, action):
    uid = message.from_user.id
    if not message.text or not message.text.strip().isdigit():
        bot.send_message(uid, "❌ Noto'g'ri ID. Faqat raqam yozing.")
        return
    target_suid = message.text.strip()
    kb = types.InlineKeyboardMarkup(row_width=3)
    for amt in [5, 10, 25, 50, 100, 500]:
        kb.add(types.InlineKeyboardButton(f"{amt} tanga", callback_data=f"bonexec_{action}_{target_suid}_{amt}"))
    bot.send_message(uid, f"🪙 Foydalanuvchi: <code>{target_suid}</code>
Miqdorni tanlang:", reply_markup=kb)

def send_admin_reply(message, target_id):
    if not message.text:
        return
    try:
        bot.send_message(target_id, f"👨‍💻 <b>Admin javobi:</b>

{html.escape(message.text)}")
        bot.send_message(message.from_user.id, "✅ Javob foydalanuvchiga yuborildi!")
    except Exception:
        bot.send_message(message.from_user.id, "❌ Xabar yuborib bo'lmadi.")

# ==========================================
# ISHGA TUSHIRISH (FLASK + POLLING)
# ==========================================
def run_bot():
    bot.infinity_polling(timeout=30, long_polling_timeout=20)

if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)
