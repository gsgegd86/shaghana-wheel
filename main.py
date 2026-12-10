"""
عجلة شغلانة — ميني أب بعجلة مكافآت
===================================
سيرفر بسيط بـ FastAPI بيقدّم:
  1) صفحة الميني-أب  ->  /
  2) لوحة الإدارة    ->  /admin
  3) طلبات JSON بسيطة تحت /api

فكرة الفصل:
- السيرفر هو اللي بيقرر الجايزة (مش المتصفح) عشان مفيش غش.
- كل حاجة بتظهر أو بتتدفع بتتظبط من لوحة الإدارة: قيم الجوايز، النسب،
  الرسائل، عدد الدعوات، أقل مبلغ سحب، والمهام.
- الحالة بتتحفظ في قاعدة بيانات (Neon Postgres مجاني) فمفيش حاجة بتضيع لما
  السيرفر ينام أو يعمل restart، وفيه نسخة احتياطية كل ساعة تتخزن وتتبعت لك.

تشغيل محلي:
    pip install -r requirements.txt
    uvicorn main:app --reload --port 8000
"""

import asyncio
import hashlib
import hmac
import json
import os
import random
import time
from pathlib import Path
from urllib.parse import parse_qsl
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import requests

import store

app = FastAPI(title="عجلة شغلانة")

# مسار فولدر static بالنسبة للملف نفسه (عشان يشتغل على أي استضافة)
BASE_DIR = Path(__file__).resolve().parent

# ملفات الواجهة في public/static. على Vercel الـ CDN بيقدّمها على طول،
# ومحليًا (أو على أي استضافة تانية) السيرفر بيقدّمها من نفس المكان.
STATIC_DIR = BASE_DIR / "public" / "static"
ASSETS = {"index.html", "admin.html", "app.js", "admin.js", "style.css", "admin.css"}

# توكن البوت بييجي من متغيّر البيئة بس (على Render: Settings → Environment).
# لو مش موجود، التطبيق بيشتغل بوضع تجريبي بلاعب واحد عشان المعاينة.
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()

# مسار كلمة السر (للتشغيل المحلي بس) لازم يتفعّل صريح بمتغيّر بيئة.
# في الإنتاج منفعّلوش خالص: الدخول للوحة من تليجرام بس.
ALLOW_LOCAL_ADMIN = os.environ.get("ALLOW_LOCAL_ADMIN", "0").strip() == "1"
INIT_DATA_MAX_AGE = 24 * 60 * 60  # ثانية

# الأدمن: أرقام تليجرام المسموح لها تفتح اللوحة. الرقم بييجي من initData الموثّق بس،
# مش من لينك ولا من قيمة بيبعتها المتصفح.
ADMIN_TELEGRAM_IDS = {x.strip() for x in os.environ.get("ADMIN_TELEGRAM_IDS", "7692467845").split(",") if x.strip()}

# سجل محاولات فتح اللوحة (آخر 10) — عشان أي محاولة برقم غلط تبان
admin_events: list[dict] = []


def _admin_event(user_id, name, allowed: bool):
    admin_events.insert(0, {
        "id": user_id or "-",
        "name": name or "-",
        "allowed": allowed,
        "at": time.strftime("%Y-%m-%d %H:%M"),
    })
    del admin_events[10:]
    print(f"[admin] id={user_id} name={name} allowed={allowed}", flush=True)

# ---------------------------------------------------------------------------
# 1) الإعدادات — كل دي بتتغير من لوحة الإدارة
# ---------------------------------------------------------------------------
settings = {
    # كلمة سر احتياطية للمعاينة المحلية بس (وضع من غير BOT_TOKEN).
    # لو مش متظبّطة في البيئة، بنولّد واحدة عشوائية كل تشغيل.
    "admin_password": os.environ.get("ADMIN_PASSWORD") or __import__("secrets").token_urlsafe(18),
    "invites_per_spin": 3,      # كام دعوة تفتح لفة واحدة
    "min_withdraw": 20,         # أقل مبلغ للسحب
}

# الرسائل اللي بتظهر للاعب. {prize} بتتبدل باسم الجايزة.
MESSAGE_KINDS = ["win", "points", "double", "nothing", "invite", "no_spins"]
messages = {
    "win":      {"title": "مبروك", "text": "طلع لك: {prize}"},
    "points":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "double":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "nothing":  {"title": "حظ أوفر", "text": "المرة الجاية تبقى أحسن"},
    "invite":   {"title": "خدت لفة", "text": "كمّلت دعواتك — لفة زيادة في العجلة"},
    "no_spins": {"title": "مش دلوقتي", "text": "خلصت لفاتك، سجّل دعوات أو خلّص مهمة"},
}

# الجوايز: كل قطاع له اسم وقيمة ووزن (احتمال ظهوره).
# القيمة معناها: cash = جنيه، points = نقاط، double = نسبة زيادة %، nothing = مفيش.
segments = [
    {"label": "50 نقطة",  "kind": "points",  "value": 50, "weight": 22},
    {"label": "حظ أوفر",  "kind": "nothing", "value": 0,  "weight": 20},
    {"label": "5 جنيه",   "kind": "cash",    "value": 5,  "weight": 14},
    {"label": "100 نقطة", "kind": "points",  "value": 100, "weight": 12},
    {"label": "10 جنيه",  "kind": "cash",    "value": 10, "weight": 8},
    {"label": "200 نقطة", "kind": "points",  "value": 200, "weight": 8},
    {"label": "دبل",      "kind": "double",  "value": 10, "weight": 8},
    {"label": "1 جنيه",   "kind": "cash",    "value": 1,  "weight": 8},
]

KIND_TEXT = {"points": "نقاط", "cash": "فلوس", "double": "زيادة %", "nothing": "مفيش جايزة"}
# ربط نوع الجايزة بمفتاح الرسالة
MSG_FOR_KIND = {"cash": "win", "points": "points", "double": "double", "nothing": "nothing"}

# المهام: كل مهمة بتدّي لفة أو فلوس أو نقاط
tasks = [
    {"id": 1, "title": "اشترك في قناة صدى القرآن", "type": "subscribe", "reward_kind": "spin",  "reward_value": 1, "done": False},
    {"id": 2, "title": "نزّل التطبيق من جوجل بلاي", "type": "download",  "reward_kind": "money", "reward_value": 2, "done": False},
    {"id": 3, "title": "تفاعل مع آخر بوست",        "type": "interact",  "reward_kind": "points", "reward_value": 60, "done": False},
]
next_task_id = 4

# اللاعبين: كل لاعب ليه حالته. المفتاح = رقم المستخدم في تليجرام.
DEMO_ID = "demo"
players: dict[str, dict] = {}


def new_player(name: str = "لاعب") -> dict:
    """حالة لاعب جديد."""
    return {"name": name, "balance": 46.5, "points": 340, "spins_left": 5, "invites": 1, "history": []}


players[DEMO_ID] = new_player("عمرو")


# ---------------------------------------------------------------------------
# 1.a) الحفظ + النسخ الاحتياطي
# ---------------------------------------------------------------------------
# الحالة بتتحفظ في قاعدة بيانات بعد كل تغيير، وبتترجع أول ما السيرفر يقوم.
# كمان كل ساعة بنعمل نسخة كاملة، وبنبعت نسخة للشات بتاع الأدمن مرة في اليوم
# أو أول ما الإعدادات/اللاعبين يتغيروا.

BACKUP_EVERY = int(os.environ.get("BACKUP_EVERY_SECONDS", "3600"))  # نسخة كل ساعة
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "24"))              # آخر 24 نسخة
BACKUP_DAILY_EVERY = 24 * 60 * 60                                    # نسخة للشات كل يوم


def _snapshot(note: str = "") -> dict:
    """صورة كاملة من كل حاجة مهمة: اللاعبين، الأرصدة، اللفات، السجل، والإعدادات."""
    return {
        "version": 1,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note,
        "settings": {k: v for k, v in settings.items() if k != "admin_password"},
        "segments": segments,
        "messages": messages,
        "tasks": tasks,
        "next_task_id": next_task_id,
        "players": players,
    }


def _apply(data: dict) -> bool:
    """رجوع الحالة من صورة محفوظة (بعد restart أو restore)."""
    global segments, tasks, next_task_id
    if not isinstance(data, dict):
        return False
    for key, value in (data.get("settings") or {}).items():
        if key in settings and key != "admin_password":
            settings[key] = value
    if isinstance(data.get("segments"), list) and len(data["segments"]) == len(segments):
        segments = data["segments"]
    for key, value in (data.get("messages") or {}).items():
        if key in messages and isinstance(value, dict):
            messages[key] = {"title": value.get("title", ""), "text": value.get("text", "")}
    if isinstance(data.get("tasks"), list):
        tasks = data["tasks"]
    try:
        next_task_id = int(data.get("next_task_id") or next_task_id)
    except (TypeError, ValueError):
        pass
    if isinstance(data.get("players"), dict) and data["players"]:
        players.clear()
        players.update(data["players"])
    return True


def _persist(note: str = "save"):
    """بنحفظ بعد كل تغيير. لو الحفظ فشل، السيرفر بيكمل وبيطبع الخطأ."""
    if not store.enabled():
        return
    try:
        store.save_state(_snapshot(note))
    except Exception as exc:  # noqa: BLE001
        print(f"[store] فشل الحفظ: {exc}", flush=True)


def _fingerprint(snap: dict) -> str:
    """بصمة للحاجات اللي بتتغير نادراً (الإعدادات واللاعبين) — مش كل لفة."""
    core = {
        "settings": snap["settings"],
        "segments": [(s["label"], s["value"], s["weight"]) for s in snap["segments"]],
        "messages": snap["messages"],
        "tasks": [(t["id"], t["title"], t["reward_kind"], t["reward_value"]) for t in snap["tasks"]],
        "players": sorted(snap["players"].keys()),
    }
    raw = json.dumps(core, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _send_to_telegram(snap: dict, why: str) -> bool:
    """بنبعت نسخة JSON للشات بتاع الأدمن نفسه — نسخة بره السيرفر خالص."""
    if not BOT_TOKEN or not ADMIN_TELEGRAM_IDS:
        return False
    body = json.dumps(snap, ensure_ascii=False, indent=1).encode()
    filename = f"shaghana-backup-{time.strftime('%Y-%m-%d-%H%M')}.json"
    sent = False
    for chat_id in ADMIN_TELEGRAM_IDS:
        try:
            res = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument",
                data={"chat_id": chat_id, "caption": f"نسخة احتياطية ({why}) — {snap['saved_at']}"},
                files={"document": (filename, body, "application/json")},
                timeout=30,
            )
            if res.ok:
                sent = True
            else:
                print(f"[backup] تليجرام رفض: {res.status_code} {res.text[:200]}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[backup] فشل الإرسال: {exc}", flush=True)
    return sent


async def backup_loop():
    """دورة النسخ: كل ساعة نسخة تتخزن، ونسخة للشات مرة في اليوم أو عند تغيير مهم."""
    await asyncio.sleep(60)
    while True:
        try:
            snap = _snapshot("auto")
            snapshot_id = store.save_snapshot(snap, "auto", keep=BACKUP_KEEP)
            store.set_meta("last_snapshot_at", str(int(time.time())))
            fingerprint = _fingerprint(snap)
            last_sent_at = float(store.get_meta("last_sent_at") or 0)
            changed = fingerprint != (store.get_meta("last_fingerprint") or "")
            due_daily = (time.time() - last_sent_at) >= BACKUP_DAILY_EVERY
            sent = False
            if changed or due_daily:
                why = "تغيير في الإعدادات أو اللاعبين" if changed else "نسخة اليوم"
                sent = _send_to_telegram(snap, why)
                if sent:
                    store.set_meta("last_sent_at", str(int(time.time())))
                    store.set_meta("last_fingerprint", fingerprint)
            print(f"[backup] نسخة #{snapshot_id} | اتبعتت للشات: {'أيوة' if sent else 'لأ'}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[backup] فشلت الدورة: {exc}", flush=True)
        await asyncio.sleep(BACKUP_EVERY)


# على الاستضافات اللي بتشغّل التطبيق كـ Function (زي Vercel) مفيش عملية طويلة
# عايشة، فمفيش دورة في الخلفية. عشان كده بنعمل نفس الشغل بشكل "كسول": أول ما
# ييجي أي طلب، بنحمّل الحالة لو لسه محمّلتش، وبنشوف هل حان وقت نسخة جديدة.
_loaded = False
_last_check = 0.0


def _ensure_ready():
    """تتحمّل أول طلب: تحميل الحالة المحفوظة + نسخة احتياطية لو حان وقتها."""
    global _loaded, _last_check
    if not store.enabled():
        return
    now = time.time()
    if not _loaded:
        try:
            store.init()
            saved = store.load_state()
            if saved and _apply(saved):
                print(f"[store] رجعت الحالة المحفوظة ({saved.get('saved_at')})", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل التحميل: {exc}", flush=True)
        _loaded = True
    # بنفكر نعمل نسخة على الأكثر كل ٥ دقايق، عشان كل طلب ميعملش استعلام زيادة
    if now - _last_check < 300:
        return
    _last_check = now
    try:
        last_snapshot = float(store.get_meta("last_snapshot_at") or 0)
        if now - last_snapshot >= BACKUP_EVERY:
            snap = _snapshot("auto")
            store.save_snapshot(snap, "auto", keep=BACKUP_KEEP)
            store.set_meta("last_snapshot_at", str(int(now)))
            fingerprint = _fingerprint(snap)
            changed = fingerprint != (store.get_meta("last_fingerprint") or "")
            last_sent_at = float(store.get_meta("last_sent_at") or 0)
            if changed or (now - last_sent_at) >= BACKUP_DAILY_EVERY:
                why = "تغيير في الإعدادات أو اللاعبين" if changed else "نسخة اليوم"
                if _send_to_telegram(snap, why):
                    store.set_meta("last_sent_at", str(int(now)))
                    store.set_meta("last_fingerprint", fingerprint)
    except Exception as exc:  # noqa: BLE001
        print(f"[backup] فشلت النسخة: {exc}", flush=True)


@app.middleware("http")
async def lifecycle(request, call_next):
    """بنضمن إن الحالة محمّلة والنسخة الاحتياطية بتحصل على أي استضافة."""
    _ensure_ready()
    return await call_next(request)


# ---------------------------------------------------------------------------
# 1.b) التحقق من تليجرام (initData)
# ---------------------------------------------------------------------------
def verify_init_data(init_data: str) -> dict | None:
    """التحقق من توقيع initData اللي بيبعته تليجرام مع الميني-أب.

    الخطوات زي ما هي في توثيق تليجرام:
      1) secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
      2) data_check_string = كل الحقول ما عدا hash مرتبة أبجدياً بصيغة key=value
         ومفصولة بـ سطر جديد
      3) hash = HMAC_SHA256(key=secret_key, msg=data_check_string)
    لو التوقيع مطابق والتاريخ حديث، بنرجّع بيانات المستخدم.
    """
    if not BOT_TOKEN or not init_data:
        return None

    try:
        pairs = dict(parse_qsl(init_data, strict_parsing=True))
    except ValueError:
        return None

    received_hash = pairs.pop("hash", "")
    if not received_hash:
        return None

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calculated = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calculated, received_hash):
        return None

    # منع إعادة استخدام بيانات قديمة
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    if time.time() - auth_date > INIT_DATA_MAX_AGE:
        return None

    try:
        return json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError:
        return None


def current_player(x_telegram_init_data: str | None = Header(default=None)) -> dict:
    """كل طلب بيجيب اللاعب بتاعه من initData.

    - لو مفيش BOT_TOKEN (وضع المعاينة): بنستخدم اللاعب التجريبي.
    - لو فيه توكن: لازم initData سليم، وإلا 401.
    """
    if not BOT_TOKEN:
        return players[DEMO_ID]

    user = verify_init_data(x_telegram_init_data or "")
    if not user or "id" not in user:
        raise HTTPException(status_code=401, detail="افتح التطبيق من تليجرام")

    uid = str(user["id"])
    if uid not in players:
        name = user.get("first_name") or user.get("username") or "لاعب"
        players[uid] = new_player(name)
        _persist("player-new")
    else:
        # بنحدّث الاسم لو اتغير في تليجرام
        players[uid]["name"] = user.get("first_name") or players[uid]["name"]
    return players[uid]


def _log(player: dict, kind: str, text: str, amount: float = 0.0):
    """تسجيل عملية في سجل حركة اللاعب (آخر 20 عملية)."""
    player["history"].insert(0, {"kind": kind, "text": text, "amount": amount})
    del player["history"][20:]


def _pick_segment() -> int:
    """اختيار القطاع بالقرعة حسب الأوزان الحالية."""
    weights = [max(0, s["weight"]) for s in segments]
    if sum(weights) == 0:
        return random.randrange(len(segments))
    return random.choices(range(len(segments)), weights=weights, k=1)[0]


def _message(kind: str, prize: str = "") -> dict:
    """نص الرسالة من الإعدادات، مع تبديل {prize}."""
    m = messages.get(kind, {"title": "", "text": ""})
    return {"title": m["title"], "text": m["text"].replace("{prize}", prize)}


def admin_user(
    request: Request,
    x_admin_key: str | None = Header(default=None),
    x_telegram_init_data: str | None = Header(default=None),
):
    """بوابة اللوحة.

    - لو البوت متظبّط (BOT_TOKEN موجود): لازم initData موثّق، ورقم المستخدم
      لازم يكون في ADMIN_TELEGRAM_IDS. مفيش أي طريقة تانية للدخول.
    - لو مفيش توكن (معاينة محلية): كلمة السر، ومن localhost بس.
    """
    if BOT_TOKEN:
        user = verify_init_data(x_telegram_init_data or "")
        if not user or "id" not in user:
            _admin_event(None, None, False)
            raise HTTPException(status_code=403, detail="اللوحة بتتفتح من تليجرام بس")
        uid = str(user["id"])
        allowed = uid in ADMIN_TELEGRAM_IDS
        _admin_event(uid, user.get("first_name") or user.get("username"), allowed)
        if not allowed:
            raise HTTPException(status_code=403, detail="الحساب ده مش مصرّح له باللوحة")
        return user

    if not ALLOW_LOCAL_ADMIN:
        raise HTTPException(status_code=403, detail="اللوحة بتتفتح من تليجرام بس")
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="اللوحة بتتفتح من تليجرام بس")
    if x_admin_key != settings["admin_password"]:
        raise HTTPException(status_code=401, detail="كلمة السر غلط")
    return {"id": DEMO_ID, "first_name": "معاينة"}


# ---------------------------------------------------------------------------
# 2) طلبات المستخدم
# ---------------------------------------------------------------------------
@app.get("/api/state")
def get_state(state=Depends(current_player)):
    return {
        **state,
        "segments": [s["label"] for s in segments],
        "tasks": tasks,
        "invites_per_spin": settings["invites_per_spin"],
        "min_withdraw": settings["min_withdraw"],
        "messages": messages,
    }


@app.post("/api/spin")
def spin(state=Depends(current_player)):
    if state["spins_left"] <= 0:
        return {"ok": False, "message": _message("no_spins"), "error": _message("no_spins")["text"]}

    index = _pick_segment()
    seg = segments[index]
    state["spins_left"] -= 1

    if seg["kind"] == "cash":
        state["balance"] += seg["value"]
        _log(state, "win", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "points":
        state["points"] += seg["value"]
        _log(state, "points", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "double":
        bonus = max(10, int(state["points"] * seg["value"] / 100))
        state["points"] += bonus
        _log(state, "points", f"{seg['label']} زوّد نقاطك +{bonus}", bonus)
    else:
        _log(state, "nothing", seg["label"], 0)

    _persist("spin")
    return {
        "ok": True,
        "index": index,
        "prize": seg["label"],
        "kind": seg["kind"],
        "message": _message(MSG_FOR_KIND.get(seg["kind"], "win"), seg["label"]),
        "balance": state["balance"],
        "points": state["points"],
        "spins_left": state["spins_left"],
    }


@app.post("/api/task/{task_id}")
def do_task(task_id: int, state=Depends(current_player)):
    task = next((t for t in tasks if t["id"] == task_id), None)
    if not task:
        return {"ok": False, "error": "مهمة غير معروفة"}
    if task["done"]:
        return {"ok": False, "error": "المهمة دي خلصت خلاص"}

    if task["reward_kind"] == "spin":
        state["spins_left"] += task["reward_value"]
        _log(state, "spin", f"خلصت «{task['title']}» +{task['reward_value']} لفة", 0)
    elif task["reward_kind"] == "money":
        state["balance"] += task["reward_value"]
        _log(state, "win", f"خلصت «{task['title']}»", task["reward_value"])
    else:
        state["points"] += task["reward_value"]
        _log(state, "points", f"خلصت «{task['title']}» +{task['reward_value']} نقطة", task["reward_value"])

    task["done"] = True
    _persist("task")
    return {"ok": True, "balance": state["balance"], "points": state["points"], "spins_left": state["spins_left"]}


@app.post("/api/invite")
def invite(state=Depends(current_player)):
    """تسجيل دعوة: كل عدد دعوات معين بيفتح لفة."""
    state["invites"] += 1
    need = settings["invites_per_spin"]
    if need > 0 and state["invites"] % need == 0:
        state["spins_left"] += 1
        _log(state, "spin", f"كمّلت {need} دعوات — خدت لفة زيادة", 0)
        _persist("invite")
        return {"ok": True, "got_spin": True, "message": _message("invite"),
                "invites": state["invites"], "spins_left": state["spins_left"]}
    _persist("invite")
    return {"ok": True, "got_spin": False, "invites": state["invites"], "spins_left": state["spins_left"]}


class Withdraw(BaseModel):
    amount: float
    method: str = "فودافون كاش"


@app.post("/api/withdraw")
def withdraw(req: Withdraw, state=Depends(current_player)):
    if req.amount < settings["min_withdraw"]:
        return {"ok": False, "error": f"أقل مبلغ للسحب {settings['min_withdraw']} جنيه"}
    if req.amount > state["balance"]:
        return {"ok": False, "error": "المبلغ أكبر من رصيدك"}

    state["balance"] -= req.amount
    _log(state, "withdraw", f"طلب سحب {req.amount:g} جنيه — {req.method}", -req.amount)
    _persist("withdraw")
    return {
        "ok": True,
        "message": f"اتسجل طلب سحب {req.amount:g} جنيه على {req.method}. هيتم الرد عليك على نفس الرقم.",
        "balance": state["balance"],
    }


# ---------------------------------------------------------------------------
# 3) لوحة الإدارة
# ---------------------------------------------------------------------------
@app.get("/api/admin/config")
def admin_config(user=Depends(admin_user)):
    """إعدادات اللوحة. الوصول محكوم بـ admin_user."""
    total = sum(max(0, s["weight"]) for s in segments) or 1
    return {
        "settings": {k: v for k, v in settings.items() if k != "admin_password"},
        "segments": [{**s, "kind_text": KIND_TEXT.get(s["kind"], s["kind"]),
                      "percent": round(max(0, s["weight"]) / total * 100, 1)} for s in segments],
        "messages": messages,
        "message_kinds": MESSAGE_KINDS,
        "tasks": tasks,
        "players": [{"id": pid, "name": p["name"], "balance": p["balance"],
                     "points": p["points"], "spins_left": p["spins_left"], "invites": p["invites"]}
                    for pid, p in list(players.items())[:10]],
        "me": {"id": str(user.get("id", "")), "name": user.get("first_name") or user.get("username") or ""},
        "admin_events": admin_events,
    }


class AdminSettings(BaseModel):
    invites_per_spin: int
    min_withdraw: float


@app.post("/api/admin/settings")
def admin_settings(body: AdminSettings, user=Depends(admin_user)):
    settings["invites_per_spin"] = max(1, body.invites_per_spin)
    settings["min_withdraw"] = max(1, body.min_withdraw)
    _persist("admin-settings")
    return {"ok": True, "settings": {k: v for k, v in settings.items() if k != "admin_password"}}


class SegmentIn(BaseModel):
    label: str
    value: float
    weight: float


class SegmentsIn(BaseModel):
    segments: list[SegmentIn]


@app.post("/api/admin/segments")
def admin_segments(body: SegmentsIn, user=Depends(admin_user)):
    """تعديل اسم الجايزة وقيمتها ووزنها. النوع (cash/points/double/nothing) ثابت."""
    if len(body.segments) != len(segments):
        return {"ok": False, "error": "عدد القطاعات مش مطابق"}
    for seg, new in zip(segments, body.segments):
        seg["label"] = new.label.strip() or seg["label"]
        seg["value"] = max(0, float(new.value))
        seg["weight"] = max(0.0, float(new.weight))
    _persist("admin-segments")
    return {"ok": True, "segments": segments}


class MessageIn(BaseModel):
    title: str
    text: str


class MessagesIn(BaseModel):
    messages: dict[str, MessageIn]


@app.post("/api/admin/messages")
def admin_messages(body: MessagesIn, user=Depends(admin_user)):
    for kind, msg in body.messages.items():
        if kind in MESSAGE_KINDS:
            messages[kind] = {"title": msg.title.strip(), "text": msg.text.strip()}
    _persist("admin-messages")
    return {"ok": True, "messages": messages}


class NewTask(BaseModel):
    title: str
    type: Literal["subscribe", "download", "interact"] = "interact"
    reward_kind: Literal["spin", "money", "points"] = "spin"
    reward_value: float = 1


@app.post("/api/admin/tasks")
def admin_add_task(body: NewTask, user=Depends(admin_user)):
    global next_task_id
    if not body.title.strip():
        return {"ok": False, "error": "اكتب اسم المهمة"}
    task = {
        "id": next_task_id,
        "title": body.title.strip(),
        "type": body.type,
        "reward_kind": body.reward_kind,
        "reward_value": body.reward_value,
        "done": False,
    }
    next_task_id += 1
    tasks.append(task)
    _persist("admin-task-add")
    return {"ok": True, "task": task}


@app.delete("/api/admin/tasks/{task_id}")
def admin_delete_task(task_id: int, user=Depends(admin_user)):
    global tasks
    tasks = [t for t in tasks if t["id"] != task_id]
    _persist("admin-task-delete")
    return {"ok": True, "tasks": tasks}


@app.post("/api/admin/reset")
def admin_reset(user=Depends(admin_user)):
    """رجوع حالة كل اللاعبين لأولها (مش بيرجّع الإعدادات)."""
    for pid, player in players.items():
        fresh = new_player(player["name"])
        player.update(fresh)
    for t in tasks:
        t["done"] = False
    _persist("admin-reset")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 4) الصفحات
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/admin")
def admin_page():
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/healthz")
def healthz():
    """نقطة صحة بسيطة بتستخدمها بعض الاستضافات."""
    return {"ok": True}


@app.get("/static/{name}")
def static_file(name: str):
    """بنقدّم ملفات الواجهة من فولدر المشروع، وبس الملفات المسموح بيها."""
    if name not in ASSETS:
        raise HTTPException(status_code=404, detail="مش موجود")
    path = STATIC_DIR / name
    if not path.exists():
        path = BASE_DIR / name
    return FileResponse(path)


@app.on_event("startup")
async def on_startup():
    """أول ما السيرفر يقوم: نحمّل الحالة المحفوظة ونشغّل دورة النسخ."""
    if store.enabled():
        try:
            store.init()
            saved = store.load_state()
            if saved and _apply(saved):
                print(f"[store] رجعت الحالة المحفوظة ({saved.get('saved_at')})", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل التحميل: {exc}", flush=True)
    else:
        print("[store] مفيش DATABASE_URL — الحالة في الذاكرة بس", flush=True)
    asyncio.create_task(backup_loop())


# ---------------------------------------------------------------------------
# 3.b) النسخ الاحتياطي والاسترجاع (من اللوحة)
# ---------------------------------------------------------------------------
@app.get("/api/admin/snapshots")
def admin_snapshots(user=Depends(admin_user)):
    """آخر النسخ المحفوظة في قاعدة البيانات."""
    if not store.enabled():
        return {"enabled": False, "snapshots": []}
    return {"enabled": True, "snapshots": store.list_snapshots(limit=BACKUP_KEEP)}


@app.post("/api/admin/backup")
def admin_backup(user=Depends(admin_user)):
    """نسخة دلوقتي: تتخزن في القاعدة وتتبعت للشات بتاعك."""
    snap = _snapshot("manual")
    snapshot_id = 0
    if store.enabled():
        snapshot_id = store.save_snapshot(snap, "manual", keep=BACKUP_KEEP)
    sent = _send_to_telegram(snap, "نسخة يدوية")
    if sent and store.enabled():
        store.set_meta("last_sent_at", str(int(time.time())))
        store.set_meta("last_fingerprint", _fingerprint(snap))
    return {"ok": True, "id": snapshot_id, "sent": sent, "saved_at": snap["saved_at"]}


@app.get("/api/admin/export")
def admin_export(user=Depends(admin_user)):
    """تنزيل نسخة JSON على جهازك."""
    snap = _snapshot("export")
    name = f"shaghana-{time.strftime('%Y-%m-%d-%H%M')}.json"
    return JSONResponse(snap, headers={"Content-Disposition": f'attachment; filename="{name}"'})


class RestoreIn(BaseModel):
    snapshot_id: int | None = None
    data: dict | None = None


@app.post("/api/admin/restore")
def admin_restore(body: RestoreIn, user=Depends(admin_user)):
    """رجوع الحالة من نسخة محفوظة (برقم النسخة، أو من ملف JSON)."""
    snap = body.data
    if snap is None:
        if not body.snapshot_id:
            return {"ok": False, "error": "اختار نسخة الأول"}
        if not store.enabled():
            return {"ok": False, "error": "مفيش قاعدة بيانات"}
        snap = store.get_snapshot(body.snapshot_id)
    if not snap:
        return {"ok": False, "error": "النسخة مش موجودة"}
    _apply(snap)
    _persist("restore")
    return {
        "ok": True,
        "restored_from": snap.get("saved_at"),
        "players": len(players),
        "balances": {pid: p["balance"] for pid, p in list(players.items())[:5]},
        "min_withdraw": settings["min_withdraw"],
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "7860")))
