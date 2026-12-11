"""
عجلة الحظ — ميني أب بعجلة مكافآت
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
import base64
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import requests

import store

app = FastAPI(title="عجلة الحظ")

# مسار فولدر static بالنسبة للملف نفسه (عشان يشتغل على أي استضافة)
BASE_DIR = Path(__file__).resolve().parent

# ملفات الواجهة في public/static. على Vercel الـ CDN بيقدّمها على طول،
# ومحليًا (أو على أي استضافة تانية) السيرفر بيقدّمها من نفس المكان.
STATIC_DIR = BASE_DIR / "public" / "static"
ASSETS = {"index.html", "admin.html", "app.js", "admin.js", "style.css", "admin.css", "tap.mp3", "spin.mp3"}

# توكن البوت بييجي من متغيّر البيئة بس (على Render: Settings → Environment).
# لو مش موجود، التطبيق بيشتغل بوضع تجريبي بلاعب واحد عشان المعاينة.
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
# عنوان التطبيق اللي أزرار البوت بتفتحه، واسم البوت اللي بيتبني منه لينك الدعوة
APP_URL = (os.environ.get("PUBLIC_APP_URL") or "https://shaghana-wheel.vercel.app").rstrip("/")
BOT_USERNAME_FALLBACK = os.environ.get("BOT_USERNAME", "ShaghanaRewardsBot").strip()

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
    "double_max_bonus": 100,    # أقصى زيادة من جايزة الدبل (نقطة) — سقف يحمي اقتصاد النقاط
    "sound_tap": True,          # صوت الدوسة
    "sound_spin": True,         # صوت العجلة وهي بتلف
    "action_buttons_live": False,  # أزرار المكافآت في شاشة اللاعب (مقفولة لحد ما تتظبط)
    "welcome_text": (
        "أهلاً بيك في عجلة الحظ 🎡\n\n"
        "• لف العجلة واكسب جنيه ونقاط\n"
        "• اعزم أصحابك — كل ٣ دعوات موثّقة بتفتحلك لفة زيادة\n"
        "• اجمع نقاطك من المتجر، واطلب سحب أرباحك من المحفظة\n\n"
        "يلا نبدأ 👇"
    ),
    "invite_daily_cap": 20,     # أقصى عدد دعوات بتتحسب للاعب في اليوم
    "bot_name": "عجلة الحظ",     # اسم البوت الظاهر في تليجرام
    # صورة البوت بتتحط بس لما الصورة النهائية تكون جاهزة (الملف static/bot-photo.png)
    "bot_photo_ready": False,
    "welcome_v2": False,        # تصليح نص الترحيب المحفوظ مرة واحدة
    "welcome_v3": False,        # شيل وعد اللفات المجانية من النص المحفوظ
    "min_withdraw": 20,         # أقل مبلغ للسحب
}

# الرسائل اللي بتظهر للاعب. {prize} بتتبدل باسم الجايزة.
MESSAGE_KINDS = [
    "win", "points", "double", "nothing", "invite", "no_spins",
    "withdraw_paid", "withdraw_rejected",
    "store_pending", "store_code", "store_delivered", "store_rejected", "store_out",
    "invite_join", "invite_join_spin", "withdraw_accepted",
]
messages = {
    "win":      {"title": "مبروك", "text": "طلع لك: {prize}"},
    "points":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "double":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "nothing":  {"title": "حظ أوفر", "text": "المرة الجاية تبقى أحسن"},
    "invite":   {"title": "خدت لفة", "text": "كمّلت دعواتك الموثّقة — لفة زيادة في العجلة"},
    "no_spins": {"title": "مش دلوقتي", "text": "خلصت لفاتك، سجّل دعوات أو خلّص مهمة"},
    "withdraw_paid":     {"title": "تم الدفع", "text": "طلب سحب {amount} جنيه اتدفع. شكرًا ليك."},
    "withdraw_rejected": {"title": "❌ طلب السحب اترفض", "text": "💰 المبلغ: {amount} جنيه\n📱 الطريقة: {method}\n📍 العنوان: {address}\n📝 السبب: {reason}\n✅ المبلغ رجع لرصيدك."},
    "withdraw_accepted": {"title": "✅ تم قبول طلب السحب", "text": "💰 المبلغ: {amount} جنيه\n📱 الطريقة: {method}\n📍 العنوان: {address}\n📝 طلب سحب {amount} جنيه\n⚠️ {help}"},
    "store_pending":   {"title": "تم الطلب", "text": "طلبك «{item}» اتسجل، و{N} نقطة محفوظة لحد ما يتوافق عليه."},
    "store_code":      {"title": "الكود بتاعك", "text": "كود «{item}»: {code}"},
    "store_delivered": {"title": "تم التسليم", "text": "طلب «{item}» اتسلّم."},
    "store_rejected":  {"title": "طلب مرفوض", "text": "طلب «{item}» ماتوافقش عليه، و{N} نقطة رجعتلك."},
    "store_out":       {"title": "خلص", "text": "«{item}» خلص من المخزن."},
    "invite_join":     {"title": "دعوة جديدة", "text": "دعوة جديدة! انضم عبر رابطك {name} — فاضل {n} دعوة للفة الجاية."},
    "invite_join_spin": {"title": "مبروك، لفة زيادة", "text": "دعوة جديدة! انضم عبر رابطك {name} — وكمّلت دعواتك، خدت لفة زيادة 🎉"},
}

# ---------------------------------------------------------------------------
# 1.c) قنوات الاشتراك الإجباري
# ---------------------------------------------------------------------------
# اللاعب لازم يكون مشترك في القنوات دي قبل ما يلف. القنوات نفسها بتتحفظ
# مع باقي الحالة في قاعدة البيانات، فبتفضل موجودة بعد أي restart.

channel_gate = {"enabled": False}
forced_channels: list[dict] = []
next_channel_id = 1

# ---------------------------------------------------------------------------
# 1.d) المتجر: استبدال النقاط بحاجات (كود جاهز أو طلب يدوي)
# ---------------------------------------------------------------------------
# كل عنصر: {id, title, desc, image, price, kind, stock, codes, visible}
#   kind = "code"   → codes قائمة أكواد، وكل استبدال بياخد أول كود متستخدمش
#   kind = "manual" → stock عدد محدود (أو -1 = مفتوح)، والأدمن هو اللي بيجهزه
store_items: list[dict] = []
action_buttons: list[dict] = []      # أزرار المكافآت اللي الأدمن بيضيفها
next_action_id = 1
redemptions: list[dict] = []
next_item_id = 1
next_redemption_id = 1
next_withdrawal_id = 1
MAX_IMAGE_CHARS = 400_000  # صورة مضغوطة من المتصفح (base64) — بتتخزن في قاعدة البيانات
_CHANNEL_CACHE: dict[str, float] = {}
CHANNEL_CACHE_SECONDS = 0  # مفيش كاش: القناة الإجبارية بتتفحص من تليجرام كل مرة

# الجوايز: كل قطاع له اسم وقيمة ووزن (احتمال ظهوره).
# القيمة معناها: cash = جنيه، points = نقاط، double = نسبة زيادة %، nothing = مفيش.
segments = [
    {"label": "5 جنيه",     "kind": "cash",    "value": 5,   "weight": 30,    "color": "#1F9D5A"},
    {"label": "5 جنيه",     "kind": "cash",    "value": 5,   "weight": 28,    "color": "#FFC53D"},
    {"label": "20 جنيه",    "kind": "cash",    "value": 20,  "weight": 12,    "color": "#C9A227"},
    {"label": "20 جنيه",    "kind": "cash",    "value": 20,  "weight": 6,     "color": "#F2802B"},
    {"label": "50 جنيه",    "kind": "cash",    "value": 50,  "weight": 2,     "color": "#C6362E"},
    {"label": "500 جنيه",   "kind": "cash",    "value": 500, "weight": 0.15,  "color": "#6FD08C"},
    {"label": "لفة إضافية",  "kind": "spin",    "value": 1,   "weight": 1,     "color": "#3E6BE0"},
    {"label": "حظ أوفر",     "kind": "nothing", "value": 0,   "weight": 20.85, "color": "#17171B"},
]

# لوحة الألوان اللي بتتعرض في اللوحة جنب كل قطاع.
SEGMENT_PALETTE = [
    {"name": "أصفر", "hex": "#FFC53D"},
    {"name": "أخضر", "hex": "#1F9D5A"},
    {"name": "أسود", "hex": "#17171B"},
    {"name": "برتقاني", "hex": "#F2802B"},
    {"name": "أحمر", "hex": "#C6362E"},
    {"name": "وردي", "hex": "#E85D9E"},
    {"name": "دهبي", "hex": "#C9A227"},
    {"name": "أخضر فاتح", "hex": "#6FD08C"},
    {"name": "أزرق", "hex": "#3E6BE0"},
    {"name": "بنفسجي", "hex": "#7A5AE0"},
    {"name": "تركواز", "hex": "#2BB3A3"},
    {"name": "لبني", "hex": "#35B7D6"},
]
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _clean_color(value, fallback: str = "#1F9D5A") -> str:
    """أي لون مش hex سليم بيترجع للاحتياطي — الحفظ مبيقعش بسبب لون."""
    v = str(value or "").strip()
    if _HEX_RE.match(v):
        return v.upper()
    return fallback


_KIND_COLORS = {"nothing": "#17171B", "spin": "#3E6BE0"}
_CASH_CYCLE = ["#1F9D5A", "#FFC53D", "#C9A227", "#F2802B", "#C6362E", "#6FD08C"]


def _default_color_for(i: int, kind: str = "") -> str:
    """لون احتياطي منطقي: الأسود لحظ أوفر، الأزرق للفة، ودورة دافية للفلوس."""
    if kind in _KIND_COLORS:
        return _KIND_COLORS[kind]
    return _CASH_CYCLE[i % len(_CASH_CYCLE)]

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


TASK_TYPES = ("subscribe", "download", "interact", "proof")
PROOF_MAX_ATTEMPTS = 2          # محاولة + إعادة واحدة، وبعدها بيتقفل لحد ما الأدمن يفتحه


def _task_state(player: dict) -> dict:
    return player.setdefault("task_state", {})


def _task_rec(player: dict, task_id: int) -> dict:
    st = _task_state(player)
    return st.setdefault(str(task_id), {"status": "open", "attempts": 0, "at": "", "reason": ""})


def _player_task(task: dict, player: dict) -> dict:
    """المهمة زي ما بتظهر للاعب: ومعاها حالته هو فيها."""
    rec = _task_rec(player, task["id"])
    out = {**task, "status": rec.get("status") or "open",
           "done": rec.get("status") == "done",
           "attempts": int(rec.get("attempts", 0)),
           "reason": rec.get("reason") or ""}
    if task.get("type") == "subscribe" and task.get("channel"):
        out["link"] = _channel_link(task["channel"])
        out["channel"] = task["channel"]
    return out


def _task_reward(player: dict, task: dict) -> None:
    """صرف مكافأة مهمة مرة واحدة (النداء بيكون بعد التحقق بس)."""
    kind = task.get("reward_kind")
    value = task.get("reward_value") or 0
    if kind == "spin":
        player["spins_left"] = int(player.get("spins_left", 0)) + int(value)
        _log(player, "spin", f"خلصت «{task['title']}» +{value} لفة", 0)
    elif kind == "money":
        player["balance"] = round(float(player.get("balance", 0)) + float(value), 2)
        player["total_earned"] = round(float(player.get("total_earned", 0)) + float(value), 2)
        _log(player, "win", f"خلصت «{task['title']}»", value)
    else:
        player["points"] = int(player.get("points", 0)) + int(value)
        _log(player, "points", f"خلصت «{task['title']}» +{value} نقطة", value)


def new_player(name: str = "لاعب") -> dict:
    """حالة لاعب جديد."""
    return {
        "name": name,
        # اللاعب الجديد بيبدأ من صفر: رصيد ونقاط ولفات
        "balance": 0,
        "points": 0,
        "spins_left": 0,
        "invites": 0,
        "total_earned": 0,
        "invite_log": [],
        "history": [],
        "withdrawals": [],
        "redemptions": [],
    }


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
        "forced_channels": forced_channels,
        "channel_gate": channel_gate,
        "next_channel_id": next_channel_id,
        "store_items": store_items,
        "redemptions": redemptions,
        "next_item_id": next_item_id,
        "next_redemption_id": next_redemption_id,
        "next_withdrawal_id": next_withdrawal_id,
        "admin_adjust_log": admin_adjust_log,
        "bot": bot_state,
        "invite_seen": invite_seen,
        "pending_invites": pending_invites,
        "proofs": proofs,
        "next_proof_id": next_proof_id,
        "action_buttons": action_buttons,
        "proofs": [dict(x, image_url=f"/api/proof/image/{x['id']}") for x in proofs[-200:]],
        "next_action_id": next_action_id,
    }


_segments_migrated = False
_renamed_v1 = False
_cash_wheel_v1 = False


def _migrate_cash_wheel() -> bool:
    """ترقية لمرة واحدة: العجلة بقت جوايز فلوس بدل النقاط.

    بتشتغل بس لو المحفوظ عنده لسه فيه قطاعات نقاط/دبل/حظ أوفر، عشان ماتلغيش
    أي تعديل بيعمله بعد كده.
    """
    global _cash_wheel_v1
    if _cash_wheel_v1:
        return False
    _cash_wheel_v1 = True
    kinds = {str(x.get("kind") or "") for x in segments}
    if "spin" in kinds:
        return False
    for i, seg in enumerate(segments):
        if i < len(DEFAULT_CASH_SEGMENTS):
            segments[i] = dict(DEFAULT_CASH_SEGMENTS[i])
    return True


DEFAULT_CASH_SEGMENTS = [
    {"label": "5 جنيه", "kind": "cash", "value": 5, "weight": 30, "color": "#1F9D5A"},
    {"label": "5 جنيه", "kind": "cash", "value": 5, "weight": 28, "color": "#FFC53D"},
    {"label": "20 جنيه", "kind": "cash", "value": 20, "weight": 12, "color": "#C9A227"},
    {"label": "20 جنيه", "kind": "cash", "value": 20, "weight": 6, "color": "#F2802B"},
    {"label": "50 جنيه", "kind": "cash", "value": 50, "weight": 2, "color": "#C6362E"},
    {"label": "500 جنيه", "kind": "cash", "value": 500, "weight": 0.15, "color": "#6FD08C"},
    {"label": "لفة إضافية", "kind": "spin", "value": 1, "weight": 1, "color": "#3E6BE0"},
    {"label": "حظ أوفر", "kind": "nothing", "value": 0, "weight": 20.85, "color": "#17171B"},
]


def _migrate_welcome_v2() -> bool:
    """تصليح نص الترحيب المحفوظ مرة واحدة.

    الترقية القديمة بدّلت «شغلانة» بـ«عجلة الحظ» جوّه جملة كانت أصلاً فيها
    كلمة «عجلة»، فطلع «عجلة عجلة الحظ». وبنضيف «موثّقة» للدعوات (الدعوة مش
    بتتحسب غير بعد خطوة الاشتراك)، وبنخلي السحب طلب مش سحب مباشر.
    """
    if settings.get("welcome_v2"):
        return False
    settings["welcome_v2"] = True
    text = str(settings.get("welcome_text") or "")
    if not text:
        return True
    fixed = (text.replace("عجلة عجلة الحظ", "عجلة الحظ")
                 .replace("كل ٣ دعوات بتفتحلك", "كل ٣ دعوات موثّقة بتفتحلك")
                 .replace("واسحب فلوسك من المحفظة", "واطلب سحب أرباحك من المحفظة"))
    if fixed != text:
        settings["welcome_text"] = fixed
        print("[store] نص الترحيب اتصحح", flush=True)
    return True


def _migrate_welcome_v3() -> bool:
    """شيل وعد «٥ لفات مجاناً» من نص الترحيب المحفوظ مرة واحدة.

    اللاعبين الجدد بقوا يبدأوا من صفر، فالوعد ده مابقاش صح.
    """
    if settings.get("welcome_v3"):
        return False
    settings["welcome_v3"] = True
    text = str(settings.get("welcome_text") or "")
    if not text:
        return True
    kept = [ln for ln in text.split("\n") if "لفات مجاناً" not in ln and "لفات مجانا" not in ln]
    fixed = "\n".join(kept)
    while "\n\n\n" in fixed:
        fixed = fixed.replace("\n\n\n", "\n\n")
    fixed = fixed.strip()
    if fixed != text.strip():
        settings["welcome_text"] = fixed
        print("[store] وعد اللفات المجانية اتشال من نص الترحيب", flush=True)
    return True


def _migrate_segment_colors() -> bool:
    """ترقية لمرة واحدة: كل قطاع بياخد لون. بعد كده أي تعديل من اللوحة بيفضل زي ما هو."""
    changed = False
    for i, seg in enumerate(segments):
        if not _HEX_RE.match(str(seg.get("color") or "")):
            seg["color"] = _default_color_for(i, str(seg.get("kind") or ""))
            changed = True
    return changed


def _migrate_rename() -> bool:
    """ترقية لمرة واحدة: اسم اللعبة بقى «عجلة الحظ»، فبنغيّر النص المحفوظ عنده."""
    global _renamed_v1
    if _renamed_v1:
        return False
    _renamed_v1 = True
    changed = False
    text = str(settings.get("welcome_text") or "")
    if "شغلانة" in text:
        settings["welcome_text"] = text.replace("شغلانة", "عجلة الحظ")
        changed = True
    return changed


def _migrate_segments() -> bool:
    """ترقية لمرة واحدة: جايزة الدبل كانت بتدّي 10% بس واسمها «دبل».
    دلوقتي بقت دبل حقيقي (100%) وبسقف من الإعدادات، فالاسم بقى مطابق للمكسب."""
    changed = False
    for seg in segments:
        if seg.get("kind") == "double" and float(seg.get("value") or 0) <= 20:
            seg["value"] = 100
            if str(seg.get("label") or "").strip() in ("دبل", "دبل النقاط"):
                seg["label"] = "دبل النقاط"
            changed = True
    return changed


def _apply(data: dict) -> bool:
    """رجوع الحالة من صورة محفوظة (بعد restart أو restore)."""
    global segments, tasks, next_task_id, store_items, redemptions, next_item_id, next_redemption_id, next_withdrawal_id
    global next_channel_id, _segments_migrated, next_action_id, next_proof_id
    if not isinstance(data, dict):
        return False
    # صورة محفوظة من غير لاعبين ولا إعدادات معناها إنها مش سليمة، مش "حالة فاضية"
    if not any(isinstance(data.get(k), (dict, list)) for k in ("players", "settings", "segments")):
        return False
    for key, value in (data.get("settings") or {}).items():
        if key in settings and key != "admin_password":
            settings[key] = value
    if isinstance(data.get("segments"), list):
        # بنقبل العجلة المحفوظة مهما كان عدد قطاعاتها (من 2 لـ 16).
        # الشرط القديم كان لازم العدد يساوي الافتراضي، وده كان بيرجّع عجلة
        # الأدمن للافتراضي بعد أي restart لو عدد القطاعات اتغيّر.
        cleaned = [x for x in data["segments"] if isinstance(x, dict) and x.get("label")]
        if 2 <= len(cleaned) <= 16:
            segments = cleaned
            _segments_migrated = _migrate_segments()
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
    if isinstance(data.get("forced_channels"), list):
        forced_channels.clear()
        forced_channels.extend(data["forced_channels"])
    if isinstance(data.get("channel_gate"), dict):
        channel_gate["enabled"] = bool(data["channel_gate"].get("enabled"))
    try:
        next_channel_id = int(data.get("next_channel_id") or next_channel_id)
    except (TypeError, ValueError):
        pass
    if isinstance(data.get("store_items"), list):
        store_items.clear()
        store_items.extend(data["store_items"])
    if isinstance(data.get("redemptions"), list):
        redemptions.clear()
        redemptions.extend(data["redemptions"])
    if isinstance(data.get("bot"), dict):
        for k in ("secret", "url", "username", "display_name"):
            if isinstance(data["bot"].get(k), str):
                bot_state[k] = data["bot"][k]
        # الأعلام دي كانت بتضيع مع كل restart، فكان البوت بيعيد رفع الصورة
        # وبيحط الاسم تاني في كل تشغيل بارد. بقت بتترجع مع الحالة.
        for k in ("name_set", "photo_set"):
            if k in data["bot"]:
                bot_state[k] = bool(data["bot"][k])
    if isinstance(data.get("invite_seen"), list):
        invite_seen[:] = [str(x) for x in data["invite_seen"]][-2000:]
    if isinstance(data.get("proofs"), list):
        proofs[:] = [x for x in data["proofs"] if isinstance(x, dict)][-1000:]
    try:
        next_proof_id = int(data.get("next_proof_id") or next_proof_id)
    except (TypeError, ValueError):
        pass
    if isinstance(data.get("pending_invites"), list):
        pending_invites[:] = [x for x in data["pending_invites"] if isinstance(x, dict)][-500:]
    if isinstance(data.get("admin_adjust_log"), list):
        admin_adjust_log[:] = [x for x in data["admin_adjust_log"] if isinstance(x, dict)][:300]
    if isinstance(data.get("action_buttons"), list):
        action_buttons[:] = data["action_buttons"]
    if _migrate_cash_wheel():
        _persist("migrate-cash-wheel")
    if _migrate_segment_colors():
        _persist("migrate-segment-colors")
    if _migrate_welcome_v2():
        _persist("migrate-welcome-v2")
    if _migrate_welcome_v3():
        _persist("migrate-welcome-v3")
    if _migrate_rename():
        _persist("migrate-rename")
    try:
        next_action_id = int(data.get("next_action_id") or next_action_id)
    except (TypeError, ValueError):
        pass
    for key, target in (("next_item_id", "next_item_id"), ("next_redemption_id", "next_redemption_id"),
                        ("next_withdrawal_id", "next_withdrawal_id")):
        try:
            if data.get(key):
                globals()[target] = int(data[key])
        except (TypeError, ValueError):
            pass
    return True


def _persist(note: str = "save"):
    """بنحفظ بعد كل تغيير. لو الحفظ فشل، السيرفر بيكمل وبيطبع الخطأ.
    بس لو الحالة نفسها مش محمّلة، ممنوع أي حفظ: ده اللي بيحمي بيانات اللاعبين."""
    if not store.enabled():
        return False
    if _state_error:
        print(f"[store] رفض الحفظ ({note}): الحالة مش محمّلة — {_state_error}", flush=True)
        return False
    try:
        store.save_state(_snapshot(note))
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[store] فشل الحفظ: {exc}", flush=True)
        return False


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
        if _state_error:
            # مفيش نسخة من افتراضيات: الحالة الحقيقية لسه في قاعدة البيانات
            await asyncio.sleep(BACKUP_EVERY)
            continue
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
# لو تحميل الحالة فشل، التطبيق بيقف: بيقرأ خطأ واضح ومابيحفظش أي حاجة،
# عشان مايحصلش إن الافتراضيات تكتب فوق بيانات اللاعبين الحقيقية.
_state_error = None
_last_load_try = 0.0
LOAD_RETRY_SECONDS = 5


def _load_state():
    """بتحمّل الحالة المحفوظة. لو فشلت، بنسجّل الخطأ وبنسيب التطبيق واقف (من غير حفظ)."""
    global _loaded, _state_error, _last_load_try
    _last_load_try = time.time()
    try:
        store.init()
        saved = store.load_state()
        if saved is not None:
            if not _apply(saved):
                raise RuntimeError("الصورة المحفوظة مش سليمة")
            _state_error = None
            print(f"[store] رجعت الحالة المحفوظة ({saved.get('saved_at')})", flush=True)
            print("[welcome] " + str(settings.get("welcome_text") or "").replace("\n", " / "), flush=True)
            print("[wheel] " + str(len(segments)) + " قطاع · الألوان: "
                  + ", ".join(str(x.get("color") or "-") for x in segments), flush=True)
            if _segments_migrated:
                _persist("migrate-double")
                print("[store] ترقية جايزة الدبل لـ 100% بسقف", flush=True)
        _state_error = None
        _loaded = True
    except Exception as exc:  # noqa: BLE001
        _state_error = f"{type(exc).__name__}: {exc}"
        print(f"[store] فشل التحميل — التطبيق واقف ومش بيحفظ: {_state_error}", flush=True)


def _ensure_ready():
    """تتحمّل أول طلب: تحميل الحالة المحفوظة + نسخة احتياطية لو حان وقتها."""
    global _last_check
    if not store.enabled():
        return
    now = time.time()
    if _state_error:
        # بنحاول تاني كل شوية، عشان أي عطل شبكة مؤقت يرجع لوحده
        if now - _last_load_try >= LOAD_RETRY_SECONDS:
            _load_state()
    elif not _loaded:
        _load_state()
    if _state_error:
        return
    _ensure_bot_setup()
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
    """بنضمن إن الحالة محمّلة والنسخة الاحتياطية بتحصل على أي استضافة.
    لو التحميل فشل، بنرد ٥٠٣ على أي طلب بيانات أو حفظ بدل ما نشتغل على افتراضيات.
    القراءة بس من لوحة الإدارة بتفضل شغالة، عشان الأدمن يشوف الخطأ بنفسه."""
    _ensure_ready()
    path = request.url.path
    admin_read = path.startswith("/api/admin/") and request.method == "GET"
    if _state_error and path.startswith("/api/") and not admin_read:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "البيانات مش محمّلة دلوقتي، والتطبيق واقف ومش بيحفظ أي حاجة. جرّب بعد شوية أو كلّم الأدمن.",
                "state_load_failed": True,
            },
        )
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


def current_uid(x_telegram_init_data: str | None = Header(default=None)) -> str:
    """رقم اللاعب من initData الموثّق (أو اللاعب التجريبي في المعاينة)."""
    if not BOT_TOKEN:
        return DEMO_ID
    user = verify_init_data(x_telegram_init_data or "")
    if not user or "id" not in user:
        raise HTTPException(status_code=401, detail="افتح التطبيق من تليجرام")
    return str(user["id"])


def _is_banned(player: dict) -> bool:
    return bool(isinstance(player.get("ban"), dict) and player["ban"].get("reason"))


def _ban_block(player: dict) -> dict:
    """رسالة واحدة للاعب الموقوف: السبب وواضح إنه مش قادر يلف."""
    ban = player.get("ban") or {}
    reason = str(ban.get("reason") or "")
    return {
        "ok": False,
        "banned": True,
        "reason": reason,
        "message": {"title": "حسابك موقوف", "text": f"حسابك موقوف مؤقتاً.\nالسبب: {reason}"},
        "error": f"حسابك موقوف: {reason}",
    }


def _ensure_not_banned(player: dict) -> None:
    """بيمنع أي حركة (لفة، مهمة، شراء، سحب) من لاعب موقوف."""
    if _is_banned(player):
        raise HTTPException(status_code=403, detail=_ban_block(player))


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


def _message(kind: str, prize: str = "", **extra) -> dict:
    """نص الرسالة من الإعدادات، مع تبديل {prize} وأي حقل تاني زي {amount}."""
    m = messages.get(kind, {"title": "", "text": ""})
    text = m["text"].replace("{prize}", prize)
    for key, value in extra.items():
        text = text.replace("{" + key + "}", str(value))
    return {"title": m["title"], "text": text}


def _notify_player(user_id: str, text: str) -> bool:
    """بنبعت رسالة للاعب نفسه على تليجرام (لو عنده رقم مستخدم حقيقي)."""
    if not BOT_TOKEN or not user_id or not str(user_id).lstrip("-").isdigit():
        return False
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data={"chat_id": user_id, "text": text, "disable_web_page_preview": "true"},
            timeout=15,
        )
        if not res.ok:
            print(f"[notify] تليجرام رفض: {res.status_code} {res.text[:160]}", flush=True)
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[notify] فشل الإرسال: {exc}", flush=True)
        return False


# ---------------------------------------------------------------------------
# 1.d) البوت: الترحيب، الويبهوك، والدعوات الحقيقية
# ---------------------------------------------------------------------------
# كل حاجة البوت بيعرفها محفوظة مع الحالة، فبتفضل بعد أي restart.
bot_state = {"secret": "", "url": "", "username": ""}
invite_seen: list[str] = []       # كل من اتسجلت دعوته مرة واحدة (مفيش عدّ مكرر)
# دعوات مستنية: بتتحسب لما الشخص الجديد يعدّي خطوة الاشتراك، مش أول ما يدخل
pending_invites: list[dict] = []
PENDING_INVITE_DAYS = 7
_bot_setup_done = False


def _bot_api(method: str, payload: dict) -> dict | None:
    """نداء لأي method في Telegram Bot API."""
    if not BOT_TOKEN:
        return None
    try:
        res = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload, timeout=15)
        data = res.json() if res.content else {}
        if not data.get("ok"):
            print(f"[bot] {method} رفض: {str(data)[:200]}", flush=True)
        return data
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] {method} فشل: {exc}", flush=True)
        return None


def _bot_username() -> str:
    return bot_state.get("username") or BOT_USERNAME_FALLBACK


def _referral_link(uid: str) -> str:
    return f"https://t.me/{_bot_username()}?start=inv_{uid}"


def _welcome_keyboard() -> dict:
    """أزرار رسالة الترحيب: التطبيق + طلب السحب بس.

    القنوات مالهاش أي زرار هنا — مكانها شاشة التحقق جوه التطبيق.
    """
    return {"inline_keyboard": [
        [{"text": "🎡 افتح العجلة", "web_app": {"url": APP_URL + "/"}}],
        [{"text": "💸 اطلب سحب", "web_app": {"url": APP_URL + "/?view=wallet"}}],
    ]}


def _send_welcome(chat_id: str) -> bool:
    if not BOT_TOKEN:
        return False
    data = _bot_api("sendMessage", {
        "chat_id": chat_id,
        "text": settings.get("welcome_text") or "",
        "reply_markup": _welcome_keyboard(),
        "disable_web_page_preview": True,
    })
    return bool(data and data.get("ok"))


def _set_bot_photo() -> bool:
    """صورة البوت مرة واحدة من الملف اللي في static، وبعدين بنسيبها في حالها."""
    path = STATIC_DIR / "bot-photo.png"
    if not BOT_TOKEN or not path.exists():
        return False
    data = path.read_bytes()
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/setMyProfilePhoto",
            data={"photo": json.dumps({"type": "static", "photo": "attach://photo_file"})},
            files={"photo_file": ("bot-photo.png", data, "image/png")},
            timeout=40,
        )
        payload = res.json() if res.content else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] setMyProfilePhoto فشل: {exc}", flush=True)
        return False
    if not payload.get("ok"):
        # شكل تاني للطلب لو الأول اترفض
        try:
            res = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/setMyProfilePhoto",
                files={"photo": ("bot-photo.png", data, "image/png")},
                timeout=40,
            )
            payload = res.json() if res.content else {}
        except Exception as exc:  # noqa: BLE001
            print(f"[bot] setMyProfilePhoto فشل (محاولة تانية): {exc}", flush=True)
            return False
    if not payload.get("ok"):
        print(f"[bot] setMyProfilePhoto رفض: {str(payload)[:200]}", flush=True)
        return False
    bot_state["photo_set"] = True
    _persist("bot-photo")
    print("[bot] صورة البوت اتظبطت", flush=True)
    return True


def _ensure_bot_setup():
    """بنسجّل الويبهوك مرة واحدة من جوه التطبيق نفسه (التوكن موجود في البيئة)."""
    global _bot_setup_done
    if _bot_setup_done or not BOT_TOKEN:
        return
    target = f"{APP_URL}/api/telegram/webhook"
    # صورة البوت مرة واحدة: لازم تتجرب قبل الخروج المبكر بتاع الويبهوك،
    # وإلا مش هتتحط أبداً على نسخة الويبهوك بتاعها مسجل بالفعل.
    if not bot_state.get("photo_set"):
        _set_bot_photo()
    if bot_state.get("url") == target and bot_state.get("secret"):
        _bot_setup_done = True
        return
    me = _bot_api("getMe", {})
    if me and me.get("ok"):
        bot_state["username"] = me["result"].get("username") or bot_state.get("username") or ""
    if not bot_state.get("name_set"):
        wanted = str(settings.get("bot_name") or "").strip()
        if wanted:
            named = _bot_api("setMyName", {"name": wanted})
            if named and named.get("ok"):
                bot_state["name_set"] = True
                bot_state["display_name"] = wanted
                print(f"[bot] اسم البوت اتظبط: {wanted}", flush=True)
            else:
                print("[bot] setMyName فشل — هنجرب تاني بعدين", flush=True)
    secret = bot_state.get("secret") or secrets.token_hex(24)
    res = _bot_api("setWebhook", {
        "url": target,
        "secret_token": secret,
        "allowed_updates": ["message"],
    })
    if res and res.get("ok"):
        bot_state.update({"url": target, "secret": secret})
        _persist("bot-webhook")
        print(f"[bot] الويبهوك اتسجل: {target}", flush=True)
    _bot_setup_done = True


def _player_by_id(uid: str, name: str = "لاعب") -> dict:
    if uid not in players:
        players[uid] = new_player(name)
    return players[uid]


def _pending_invite_add(inviter_id: str, joiner_id: str, joiner_name: str = "") -> None:
    """دعوة مستنية: بتتحسب بس لما الشخص يعدّي الاشتراك."""
    pending_invites[:] = [x for x in pending_invites if x.get("joiner") != joiner_id]
    pending_invites.append({"inviter": inviter_id, "joiner": joiner_id,
                            "name": (joiner_name or "").strip()[:40], "at": int(time.time())})
    del pending_invites[:-500]


def _invite_daily_room(player: dict) -> bool:
    """هل اللاعب لسه تحت سقف الدعوات المحسوبة النهاردة؟"""
    cap = max(1, int(settings.get("invite_daily_cap") or 20))
    today = time.strftime("%Y-%m-%d")
    rec = player.get("invite_daily") or {}
    used = int(rec.get("count", 0)) if rec.get("day") == today else 0
    return used < cap


def _invite_daily_bump(player: dict) -> None:
    today = time.strftime("%Y-%m-%d")
    rec = player.get("invite_daily") or {}
    if rec.get("day") != today:
        rec = {"day": today, "count": 0}
    rec["count"] = int(rec.get("count", 0)) + 1
    player["invite_daily"] = rec


INVITE_LOG_MAX = 50


def _invite_log_add(inviter: dict, name: str, state: str, at: int | None = None) -> None:
    """بنحفظ آخر الدعوات عشان تظهر في «حسابي»: اللي خلصت واللي لسه مستنية."""
    log = inviter.get("invite_log")
    if not isinstance(log, list):
        log = []
    log.insert(0, {"name": (name or "صاحبك").strip()[:40], "state": state,
                   "at": int(at or time.time())})
    inviter["invite_log"] = log[:INVITE_LOG_MAX]


def _invite_history(player: dict, uid: str) -> list[dict]:
    """الدعوات المكتملة + المستنية لصاحب اللينك، الأحدث الأول."""
    done = [dict(x, state="done") for x in (player.get("invite_log") or []) if isinstance(x, dict)]
    pending = [{"name": x.get("name") or "صاحبك", "state": "pending", "at": int(x.get("at") or 0)}
               for x in pending_invites if str(x.get("inviter")) == str(uid)]
    rows = done + pending
    rows.sort(key=lambda r: int(r.get("at") or 0), reverse=True)
    return rows[:30]


def _invite_credit(inviter: dict, need: int, note: str = "موثّقة") -> bool:
    """بتزوّد عدّاد الدعوات، ولما يكمّل العتبة: لفة زيادة + علامة احتفال،
    والعداد يرجع صفر. العلامة بتفضل لحد ما اللاعب يشوف الاحتفال بنفسه."""
    inviter["invites"] = int(inviter.get("invites", 0)) + 1
    if inviter["invites"] < need:
        return False
    inviter["spins_left"] = int(inviter.get("spins_left", 0)) + 1
    inviter["invites"] = 0
    inviter["invite_win"] = {"need": need, "at": int(time.time()),
                             "spins": int(inviter["spins_left"])}
    _log(inviter, "spin", f"كمّلت {need} دعوات {note} — خدت لفة زيادة", 0)
    return True


def _count_pending_invite(joiner_id: str, joiner_name: str = "") -> dict | None:
    """بتتنادى لما شخص يعدّي خطوة الاشتراك: بتسجل الدعوة لصاحب اللينك."""
    now = int(time.time())
    item = next((x for x in reversed(pending_invites) if x.get("joiner") == joiner_id), None)
    if not item:
        return None
    pending_invites.remove(item)
    if now - int(item.get("at") or 0) > PENDING_INVITE_DAYS * 86400:
        print("[invite] دعوة قديمة أكتر من ٧ أيام — اتشالت", flush=True)
        _persist("invite-expired")
        return None
    inviter_id = str(item.get("inviter") or "")
    if not inviter_id.isdigit() or inviter_id == joiner_id:
        return None
    inviter = _player_by_id(inviter_id)
    if not _invite_daily_room(inviter):
        print(f"[invite] سقف اليوم اتملى للاعب {inviter_id}", flush=True)
        _persist("invite-capped")
        return {"counted": False, "capped": True}
    need = max(1, int(settings.get("invites_per_spin") or 3))
    _invite_daily_bump(inviter)
    _invite_log_add(inviter, joiner_name or str(item.get("name") or ""), "done", now)
    got_spin = _invite_credit(inviter, need)
    left = need - int(inviter.get("invites", 0))
    _persist("invite-counted")
    name = joiner_name or "صاحبك"
    if got_spin:
        text = _message("invite_join_spin", name=name, n=left)["text"]
    else:
        text = _message("invite_join", name=name, n=left)["text"]
    _notify_player(inviter_id, text)
    return {"invites": inviter["invites"], "left": left, "got_spin": got_spin}


def _register_invite(inviter_id: str, joiner_id: str, joiner_name: str) -> dict:
    """تسجيل دعوة حقيقية: نفس العداد ونفس العتبة اللي العجلة بتقراهم."""
    inviter = _player_by_id(inviter_id)
    need = max(1, int(settings.get("invites_per_spin") or 3))
    got_spin = _invite_credit(inviter, need, "موثّقة")
    left = need - int(inviter.get("invites", 0))
    _persist("invite-join")
    return {"invites": inviter["invites"], "need": need, "left": left, "got_spin": got_spin}


def _handle_update(update: dict) -> None:
    """بيرد على /start، وبيستقبل صور إثبات المهام، وبيتعامل مع أزرارها."""
    cb = update.get("callback_query") or {}
    if cb:
        _handle_callback(cb)
        return
    msg = update.get("message") or {}
    photo = msg.get("photo") or []
    if photo:
        _handle_photo(msg, photo)
        return
    text = (msg.get("text") or "").strip()
    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    chat_id = chat.get("id")
    uid = str(frm.get("id") or "")
    if not chat_id or not uid:
        return
    _maybe = players.get(uid)
    if _maybe is not None and _is_banned(_maybe):
        _bot_api("sendMessage", {"chat_id": chat_id, "text": _ban_block(_maybe)["message"]["text"]})
        return
    name = frm.get("first_name") or frm.get("username") or "صاحبك"
    if not text.startswith("/start"):
        return
    parts = text.split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    _send_welcome(str(chat_id))
    if payload.startswith("inv_"):
        inviter_id = payload[4:]
        if inviter_id.isdigit() and inviter_id != uid and uid not in invite_seen:
            invite_seen.append(uid)
            del invite_seen[:-2000]
            # مش بنحسبها دلوقتي: بتتحسب لما يعدّي خطوة الاشتراك
            _pending_invite_add(inviter_id, uid, frm.get("first_name") or frm.get("username") or "")


def _handle_photo(msg: dict, photo: list) -> None:
    """اللاعب بعت صورة: بنسأله تبعتها لأني مهمة."""
    frm = msg.get("from") or {}
    chat = msg.get("chat") or {}
    uid = str(frm.get("id") or "")
    chat_id = chat.get("id")
    if not uid or not chat_id:
        return
    file_id = photo[-1].get("file_id") if photo else ""
    if not file_id:
        return
    player = _player_by_id(uid, frm.get("first_name") or "لاعب")
    open_tasks = _player_proof_tasks(player)
    if not open_tasks:
        _bot_api("sendMessage", {
            "chat_id": chat_id,
            "text": "مفيش مهمة محتاجة صورة دلوقتي. لو خلصت مهمة قبل كده، استنى المراجعة.",
        })
        return
    proof_pending[uid] = file_id
    rows = [[{"text": t["title"], "callback_data": f"proof:{t['id']}"}] for t in open_tasks]
    _bot_api("sendMessage", {
        "chat_id": chat_id,
        "text": "استلمت الصورة ✅ — تبعتها لأني مهمة؟",
        "reply_markup": {"inline_keyboard": rows},
    })


def _handle_callback(cb: dict) -> None:
    """زرار اختيار المهمة اللي الصورة بتبعتها."""
    data = cb.get("data") or ""
    frm = cb.get("from") or {}
    uid = str(frm.get("id") or "")
    cb_id = cb.get("id") or ""
    if not data.startswith("proof:") or not uid:
        return
    task_id = data.split(":", 1)[1]
    file_id = proof_pending.get(uid) or ""
    if not task_id.isdigit() or not file_id:
        _bot_api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "الصورة خلصت، ابعت واحدة تانية."})
        return
    ok = _proof_submit(uid, frm.get("first_name") or "", int(task_id), file_id)
    proof_pending.pop(uid, None)
    task = next((t for t in tasks if t["id"] == int(task_id)), None)
    title = task.get("title") if task else "المهمة"
    _bot_api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "تم ✅" if ok else "مش متاح"})
    _bot_api("sendMessage", {
        "chat_id": frm.get("id"),
        "text": (f"وصلت صورة «{title}» ✅ — المكافأة بتتصرف بعد المراجعة، وهنبلغك هنا."
                 if ok else "مش قادر أسجل الصورة دي على المهمة. جرّب مهمة تانية أو ابعت الصورة تاني."),
    })


def _channel_rows(uid: str, fresh: bool = False) -> list[dict]:
    """صف لكل قناة: الاسم واليوزر ولينك الاشتراك، وهل هو مشترك فعلًا.

    نفس دالة الفحص اللي بوابة اللف بتستخدمها (getChatMember)، مفيش نسخة تانية.
    """
    rows = []
    player = players.get(uid) or {}
    open_done = bool(player.get("open_channels_done"))
    for ch in forced_channels:
        kind = _channel_kind(ch)
        if kind == "open" and open_done:
            # القناة غير الإجبارية بتتعرض أول مرة بس، وبعد كده مش بتسأل تاني
            continue
        chat = ch["chat"]
        link = _channel_link(chat)
        username = chat if chat.startswith("@") else ""
        joined = False
        why = ""
        if kind == "verified" and BOT_TOKEN and uid.isdigit():
            key = f"{uid}|{chat}"
            if fresh:
                _CHANNEL_CACHE.pop(key, None)
            status, why_txt = _tg_get_chat_member(chat, uid)
            joined = status == "member"
            if status == "member":
                _CHANNEL_CACHE[key] = time.time() + CHANNEL_CACHE_SECONDS
            if status == "config_error":
                why = why_txt
        elif kind == "open":
            # القناة المفتوحة مش بتتحقق، ومالهاش لزوم تعطّل حد
            joined = True
        rows.append({
            "id": ch["id"],
            "title": ch.get("title") or chat,
            "chat": chat,
            "username": username,
            "link": link,
            "kind": kind,
            "mandatory": kind == "verified",
            "joined": joined,
            "error": why,
        })
    return rows


def _gate_state(uid: str, fresh: bool = False) -> dict:
    player = players.get(uid) or {}
    rows = _channel_rows(uid, fresh=fresh)
    # في المعاينة المحلية (من غير توكن) مفيش تحقق ممكن، فالبوابة مش بتعطّل حد
    enabled = bool(channel_gate.get("enabled") and forced_channels and BOT_TOKEN)
    blocking = [r for r in rows if r["mandatory"] and not r["joined"]]
    broken = [r for r in rows if r.get("error")]
    passed = (not enabled) or (not blocking)
    if enabled and passed and rows and not player.get("open_channels_done"):
        player["open_channels_done"] = True
        _persist("open-channels-done")
    return {
        "enabled": enabled,
        "pass": passed,
        "channels": rows,
        "blocking": [r["id"] for r in blocking],
        "broken": [{"title": r["title"], "error": r["error"]} for r in broken],
    }


@app.get("/api/gate")
def gate_state(uid: str = Depends(current_uid)):
    return _gate_state(uid)


class GateVerify(BaseModel):
    name: str = ""


@app.post("/api/gate/verify")
def gate_verify(body: GateVerify, uid: str = Depends(current_uid)):
    """التحقق الحقيقي: بنسأل تليجرام عن كل قناة، وبعدها بنحسب الدعوة لو عدّى."""
    state_now = _gate_state(uid, fresh=True)
    counted = None
    if state_now["pass"]:
        counted = _count_pending_invite(uid, body.name)
    return {**state_now, "counted": counted}


def _channel_ref(chat: str) -> str:
    """تنضيف اسم القناة: @username أو رقم زي -100123، أو لينك t.me."""
    chat = (chat or "").strip()
    if not chat:
        return ""
    for prefix in ("https://", "http://"):
        if chat.startswith(prefix):
            chat = chat[len(prefix):]
    if chat.startswith("t.me/"):
        chat = chat[5:]
    chat = chat.strip().strip("/")
    if chat.startswith("@"):
        return chat
    if chat.lstrip("-").isdigit():
        return chat
    return "@" + chat


def _tg_get_chat_member(chat: str, user_id: str) -> tuple[str, str]:
    """بنسأل تليجرام: اللاعب ده مشترك في القناة؟

    بيرجّع (الحالة، السبب)، والحالة واحدة من: member / not_member / config_error.
    config_error معناها إن السؤال نفسه مش نافع (البوت مش أدمن مثلاً)، ودي مش
    نفس معنى "مش مشترك".
    """
    if not BOT_TOKEN:
        return "config_error", "توكن البوت مش متظبّط"
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember",
            data={"chat_id": chat, "user_id": user_id},
            timeout=15,
        )
        data = res.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[channels] فشل الاتصال بتليجرام: {exc}", flush=True)
        return "config_error", "مش قادر أسأل تليجرام دلوقتي"

    if not data.get("ok"):
        desc = (data.get("description") or "").lower()
        print(f"[channels] getChatMember رفض: {desc[:200]}", flush=True)
        if any(k in desc for k in ("not enough rights", "member list is inaccessible",
                                   "chat not found", "bot is not a member", "not a member")):
            return "config_error", "البوت مش أدمن في القناة دي"
        return "config_error", "مش قادر أتأكد من الاشتراك"

    result = data.get("result") or {}
    status = result.get("status", "")
    if status in ("creator", "administrator", "member"):
        return "member", ""
    if status == "restricted":
        return ("member" if result.get("is_member") is True else "not_member"), ""
    return "not_member", ""


def _uid_from_init_data(init_data: str | None) -> str:
    """رقم المستخدم من initData موثّق، أو اللاعب التجريبي في وضع المعاينة."""
    if not BOT_TOKEN:
        return DEMO_ID
    user = verify_init_data(init_data or "")
    return str(user["id"]) if user and "id" in user else ""


def _channel_kind(ch: dict) -> str:
    return "open" if (ch.get("kind") or "verified") == "open" else "verified"


def _channel_link(chat: str) -> str:
    """لينك الاشتراك اللي بيظهر للاعب."""
    chat = (chat or "").strip()
    if chat.startswith("@"):
        return f"https://t.me/{chat[1:]}"
    return ""


def _check_channel_gate(user_id: str) -> dict | None:
    """لو شرط الاشتراك شغال واللاعب مش مشترك، بيرجّع رسالة رفض واضحة.

    القنوات المفتوحة (kind=open) مش بتتحقق خالص — بتتعرض بس كلينكات اشتراك.
    """
    if not channel_gate.get("enabled") or not forced_channels:
        return None

    verified = [c for c in forced_channels if _channel_kind(c) == "verified"]
    if not verified:
        return None
    if not BOT_TOKEN:
        return None  # وضع المعاينة: مفيش تحقق ممكن

    missing = []
    for ch in verified:
        key = f"{user_id}|{ch['chat']}"
        if _CHANNEL_CACHE.get(key, 0) > time.time():
            continue
        status, why = _tg_get_chat_member(ch["chat"], user_id)
        if status == "member":
            _CHANNEL_CACHE[key] = time.time() + CHANNEL_CACHE_SECONDS
            continue
        if status == "config_error":
            name = ch.get("title") or ch["chat"]
            return {
                "ok": False,
                "need_setup": True,
                "message": {
                    "title": "مشكلة في الإعدادات",
                    "text": f"مش قادر أتأكد من الاشتراك في «{name}». {why}. كلّم الأدمن.",
                },
            }
        missing.append(ch)

    if not missing:
        return None

    names = " و ".join(f"«{c.get('title') or c['chat']}»" for c in missing)
    return {
        "ok": False,
        "need_join": [c["chat"] for c in missing],
        "need_join_links": [_channel_link(c["chat"]) for c in missing],
        "message": {
            "title": "اشترك الأول",
            "text": f"لازم تشترك في {names} الأول، وبعدها ارجع العب.",
        },
    }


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
def get_state(state=Depends(current_player), uid: str = Depends(current_uid)):
    state.setdefault("total_earned", state["balance"])
    state.setdefault("withdrawals", [])
    state.setdefault("redemptions", [])
    if _is_banned(state):
        return {"banned": True, "reason": str((state.get("ban") or {}).get("reason") or ""),
                "name": state.get("name") or ""}
    return {
        **state,
        "segments": [s["label"] for s in segments],
        "segment_kinds": [s["kind"] for s in segments],
        "segment_colors": [s.get("color") or "" for s in segments],
        "tasks": [_player_task(t, state) for t in tasks],
        "invites_per_spin": settings["invites_per_spin"],
        "invite_win": state.get("invite_win") or None,
        "invite_history": _invite_history(state, uid),
        "min_withdraw": settings["min_withdraw"],
        "messages": messages,
        "channels": _player_channels(),
        "gate": _gate_state(uid),
        "store_count": len([i for i in store_items if i.get("visible", True)]),
        "sound_tap": bool(settings.get("sound_tap", True)),
        "sound_spin": bool(settings.get("sound_spin", True)),
        "invite_link": _referral_link(uid),
        "action_buttons": _player_action_buttons(state, uid) if settings.get("action_buttons_live") else [],
    }


@app.post("/api/invite/seen")
def invite_win_seen(state=Depends(current_player)):
    """اللاعب شاف لحظة «مبروك كسبت لفة» — بعد كده بنشيل العلامة (العداد أصلاً صفر)."""
    if state.pop("invite_win", None) is not None:
        _persist("invite-seen")
    return {"ok": True, "invites": int(state.get("invites", 0))}


@app.post("/api/spin")
def spin(state=Depends(current_player), x_telegram_init_data: str | None = Header(default=None)):
    _ensure_not_banned(state)
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked
    if state["spins_left"] <= 0:
        return {"ok": False, "message": _message("no_spins"), "error": _message("no_spins")["text"]}

    index = _pick_segment()
    seg = segments[index]
    state["spins_left"] -= 1

    if seg["kind"] == "cash":
        state["balance"] += seg["value"]
        state["total_earned"] = round(state.get("total_earned", 0) + seg["value"], 2)
        _log(state, "win", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "points":
        state["points"] += seg["value"]
        _log(state, "points", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "spin":
        extra = max(1, int(seg.get("value") or 1))
        state["spins_left"] += extra
        _log(state, "spin", f"{seg['label']} +{extra} لفة", 0)
    elif seg["kind"] == "double":
        # زيادة بنسبة الجايزة (100% = دبل) بس بسقف من الإعدادات عشان الاقتصاد مايتفجّرش
        bonus = max(10, int(state["points"] * seg["value"] / 100))
        bonus = min(bonus, int(settings.get("double_max_bonus") or 100))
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
def do_task(task_id: int, state=Depends(current_player), uid: str = Depends(current_uid),
            x_telegram_init_data: str | None = Header(default=None)):
    """إنهاء مهمة. مهام الاشتراك بتتحقق من تليجرام، ومهام الإثبات بتروح للمراجعة."""
    _ensure_not_banned(state)
    task = next((t for t in tasks if t["id"] == task_id), None)
    if not task:
        return {"ok": False, "error": "مهمة غير معروفة"}
    rec = _task_rec(state, task_id)
    if rec.get("status") == "done":
        return {"ok": False, "error": "المهمة دي خلصت خلاص"}
    kind = task.get("type") or "subscribe"

    if kind == "subscribe":
        channel = (task.get("channel") or "").strip()
        if not channel:
            return {"ok": False, "error": "المهمة دي مش متظبطة: مفيش قناة محددة. كلّم الأدمن."}
        who = _uid_from_init_data(x_telegram_init_data) or uid
        if not BOT_TOKEN:
            return {"ok": False, "error": "التحقق مش متاح في المعاينة"}
        status, why = _tg_get_chat_member(channel, who)
        if status == "config_error":
            return {
                "ok": False,
                "need_setup": True,
                "error": f"مش قادر أتأكد من الاشتراك في «{task.get('title')}». {why}. كلّم الأدمن.",
            }
        if status != "member":
            return {"ok": False, "error": "لسه مش مشترك في القناة. اشترك الأول وبعدها دوس تحقق."}

    if kind == "proof":
        return {"ok": False, "error": "المهمة دي بتتحقق بصورة: ابعت الصورة للبوت وهو هيقولك تبعتها لأني مهمة."}

    if rec.get("status") == "pending_review":
        return {"ok": False, "error": "إثباتك تحت المراجعة، استنى الموافقة."}

    _task_reward(state, task)
    rec.update({"status": "done", "at": time.strftime("%Y-%m-%d %H:%M")})
    task["done"] = True
    _persist("task")
    return {"ok": True, "balance": state["balance"], "points": state["points"],
            "spins_left": state["spins_left"], "task_state": rec}


# ---------------------------------------------------------------------------
# 2.c) مهام الإثبات بالصورة (البوت بيستقبل الصورة، والأدمن بيراجعها)
# ---------------------------------------------------------------------------
proofs: list[dict] = []          # {id, task_id, user_id, user_name, file_id, at, status, reason, attempts}
next_proof_id = 1
proof_pending: dict = {}         # user_id -> file_id لحد ما يختار المهمة


def _player_proof_tasks(player: dict) -> list[dict]:
    """المهام اللي اللاعب لسه يقدر يبعت لها صورة."""
    out = []
    for t in tasks:
        if (t.get("type") or "") != "proof":
            continue
        rec = _task_rec(player, t["id"])
        if rec.get("status") == "done":
            continue
        if rec.get("status") == "locked":
            continue
        if rec.get("status") == "pending_review":
            continue
        out.append(t)
    return out


def _proof_submit(user_id: str, user_name: str, task_id: int, file_id: str) -> bool:
    global next_proof_id
    player = _player_by_id(user_id, user_name or "لاعب")
    task = next((t for t in tasks if t["id"] == task_id and (t.get("type") or "") == "proof"), None)
    if not task:
        return False
    rec = _task_rec(player, task_id)
    if rec.get("status") in ("done", "locked", "pending_review"):
        return False
    rec["attempts"] = int(rec.get("attempts", 0)) + 1
    rec["status"] = "pending_review"
    rec["at"] = time.strftime("%Y-%m-%d %H:%M")
    proofs.append({
        "id": next_proof_id,
        "task_id": task_id,
        "task_title": task.get("title") or "",
        "user_id": user_id,
        "user_name": player.get("name") or user_name,
        "file_id": file_id,
        "at": rec["at"],
        "status": "pending",
        "reason": "",
        "attempts": rec["attempts"],
    })
    next_proof_id += 1
    _persist("proof-submit")
    return True


class ProofDecision(BaseModel):
    action: Literal["approve", "reject"] = "approve"
    reason: str = ""


@app.post("/api/admin/proofs/{pid}/decision")
def admin_proof_decision(pid: int, body: ProofDecision, user=Depends(admin_user)):
    """قرار الأدمن على إثبات صورة: موافقة بتصرف المكافأة، ورفض بيرجّع السبب للاعب."""
    proof = next((x for x in proofs if x["id"] == pid), None)
    if not proof:
        return {"ok": False, "error": "الإثبات مش موجود"}
    if proof.get("status") != "pending":
        return {"ok": False, "error": "الإثبات ده اتقرر خلاص"}
    player = _player_by_id(proof["user_id"], proof.get("user_name") or "لاعب")
    rec = _task_rec(player, proof["task_id"])
    task = next((t for t in tasks if t["id"] == proof["task_id"]), None)
    if body.action == "approve":
        _task_reward(player, task or {"title": proof.get("task_title") or "مهمة", "reward_kind": "points", "reward_value": 0})
        rec.update({"status": "done", "at": time.strftime("%Y-%m-%d %H:%M")})
        proof["status"] = "approved"
        _notify_player(proof["user_id"], f"تم قبول إثبات «{proof.get('task_title')}» ✅ — المكافأة وصلت.")
    else:
        reason = (body.reason or "").strip()
        if not reason:
            return {"ok": False, "error": "اكتب سبب الرفض الأول"}
        proof["status"] = "rejected"
        proof["reason"] = reason
        attempts = int(rec.get("attempts", 0))
        rec["status"] = "locked" if attempts >= PROOF_MAX_ATTEMPTS else "rejected"
        rec["reason"] = reason
        left = max(0, PROOF_MAX_ATTEMPTS - attempts)
        tail = "مش هينفع تبعت تاني — كلّم الأدمن." if left == 0 else f"فاضلك {left} محاولة واحدة، ابعت صورة أوضح."
        _notify_player(proof["user_id"], f"إثبات «{proof.get('task_title')}» اترفض.\nالسبب: {reason}\n{tail}")
    _persist("proof-decision")
    return {"ok": True, "proof": proof}


@app.post("/api/admin/proofs/{pid}/reopen")
def admin_proof_reopen(pid: int, user=Depends(admin_user)):
    """فتح محاولة جديدة للاعب بعد ما اتقفل."""
    proof = next((x for x in proofs if x["id"] == pid), None)
    if not proof:
        return {"ok": False, "error": "الإثبات مش موجود"}
    player = _player_by_id(proof["user_id"], proof.get("user_name") or "لاعب")
    rec = _task_rec(player, proof["task_id"])
    rec.update({"status": "open", "attempts": 0, "reason": ""})
    proof["status"] = "reopened"
    _persist("proof-reopen")
    _notify_player(proof["user_id"], f"الأدمن فتح لك محاولة جديدة في «{proof.get('task_title')}». ابعت الصورة تاني.")
    return {"ok": True, "proof": proof}


@app.get("/api/proof/image/{pid}")
def proof_image(pid: int):
    """صورة الإثبات بتتجاب من تليجرام بالتوكن، مش متخزنة عندنا."""
    proof = next((p for p in proofs if p["id"] == pid), None)
    if not proof or not BOT_TOKEN:
        raise HTTPException(status_code=404, detail="مش موجود")
    info = _bot_api("getFile", {"file_id": proof["file_id"]})
    path = ((info or {}).get("result") or {}).get("file_path")
    if not path:
        raise HTTPException(status_code=404, detail="الصورة مش متاحة")
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{path}"
    try:
        res = requests.get(url, timeout=20)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="تعذر تحميل الصورة")
    if not res.ok:
        raise HTTPException(status_code=502, detail="تعذر تحميل الصورة")
    return Response(content=res.content, media_type=res.headers.get("content-type") or "image/jpeg")


@app.get("/api/invite/link")
def invite_link(uid: str = Depends(current_uid)):
    """لينك الدعوة الحقيقي. الدعوة بتتحسب لما حد يدخل من اللينك، مش لما تدوس إنت."""
    need = max(1, int(settings.get("invites_per_spin") or 3))
    player = _player_by_id(uid)
    invites = int(player.get("invites", 0))
    return {
        "ok": True,
        "link": _referral_link(uid),
        "invites": invites,
        "need": need,
        "left": need - (invites % need),
        "bot": _bot_username(),
    }


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request):
    """تيليجرام بيبعت هنا أي رسالة للبوت (بس بالسر اللي إحنا حاطينه)."""
    expected = bot_state.get("secret") or ""
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not expected or not hmac.compare_digest(got, expected):
        raise HTTPException(status_code=403, detail="no")
    try:
        update = await request.json()
    except Exception:  # noqa: BLE001
        return {"ok": True}
    try:
        _handle_update(update)
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] فشل معالجة تحديث: {exc}", flush=True)
    return {"ok": True}


def _player_channels() -> list[dict]:
    """القنوات اللي بتتعرض للاعب في التطبيق."""
    if not channel_gate.get("enabled"):
        return []
    return [
        {
            "id": c["id"],
            "title": c.get("title") or c["chat"],
            "chat": c["chat"],
            "kind": _channel_kind(c),
            "link": _channel_link(c["chat"]),
        }
        for c in forced_channels
    ]


class Withdraw(BaseModel):
    amount: float
    method: str = "فودافون كاش"
    phone: str = ""


@app.post("/api/withdraw")
def withdraw(req: Withdraw, state=Depends(current_player),
             x_telegram_init_data: str | None = Header(default=None)):
    """طلب سحب: المبلغ بيتحجز من الرصيد، والأدمن هو اللي بيوافق ويدفع بره التطبيق.

    مفيش أي تحويل أوتوماتيك ومفيش أي بوابة دفع — السيرفر بيسجل الطلب والقرار بس.
    """
    _ensure_not_banned(state)
    global next_withdrawal_id
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked
    if req.amount < settings["min_withdraw"]:
        return {"ok": False, "error": f"أقل مبلغ للسحب {settings['min_withdraw']} جنيه"}
    if req.amount > state["balance"]:
        return {"ok": False, "error": "المبلغ أكبر من رصيدك"}

    state.setdefault("withdrawals", [])
    state["balance"] = round(state["balance"] - req.amount, 2)
    rec = {
        "id": next_withdrawal_id,
        "amount": round(req.amount, 2),
        "method": req.method,
        "phone": (req.phone or "").strip(),
        "status": "pending",
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "decided_at": "",
    }
    next_withdrawal_id += 1
    state["withdrawals"].insert(0, rec)
    _log(state, "withdraw", f"طلب سحب {req.amount:g} جنيه — {req.method}", -req.amount)
    _persist("withdraw-request")
    return {
        "ok": True,
        "message": f"اتسجل طلب سحب {req.amount:g} جنيه على {req.method}. هيتوافق عليه ويتدفع، وهيوصلك إشعار على تليجرام.",
        "balance": state["balance"],
        "request": rec,
    }


# ---------------------------------------------------------------------------
# 2.b) المتجر: استبدال النقاط
# ---------------------------------------------------------------------------
def _stock_left(item: dict) -> int:
    """المخزون المتاح: لعنصر كود = الأكواد اللي متستخدمتش، ولليدوي = stock."""
    if item.get("kind") == "code":
        return len([c for c in item.get("codes", []) if not c.get("used_by")])
    stock = int(item.get("stock", -1))
    return stock if stock >= 0 else 999999


# صور المتجر بتتخزن في سطر لوحدها في قاعدة البيانات (مش جوه حالة اللعبة)،
# وبتتقدم من endpoint لوحده مع كاش طويل عشان الحالة تفضل صغيرة على الموبايل.
_image_memory: dict[int, tuple[str, str]] = {}


def _split_data_url(data_url: str) -> tuple[str, str]:
    """data:image/jpeg;base64,.... → (الميم تايب، البيس64)."""
    data_url = (data_url or "").strip()
    if not data_url.startswith("data:") or "," not in data_url:
        return "", ""
    head, b64 = data_url.split(",", 1)
    mime = head[5:].split(";")[0] or "image/jpeg"
    if not mime.startswith("image/"):
        return "", ""
    return mime, b64


def _save_item_image(item_id: int, data_url: str) -> str:
    """بنحفظ الصورة ونرجّع رقم إصدار قصير (للكاش بستينج)."""
    mime, b64 = _split_data_url(data_url)
    if not b64:
        return ""
    version = hashlib.sha256(b64.encode()).hexdigest()[:8]
    if store.enabled():
        try:
            store.save_item_image(item_id, mime, b64)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل حفظ الصورة: {exc}", flush=True)
            _image_memory[item_id] = (mime, b64)
    else:
        _image_memory[item_id] = (mime, b64)
    return version


def _drop_item_image(item_id: int):
    _image_memory.pop(item_id, None)
    if store.enabled():
        try:
            store.delete_item_image(item_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل مسح الصورة: {exc}", flush=True)


@app.get("/api/store/image/{item_id}")
def store_image(item_id: int):
    """صورة عنصر المتجر. كاش طويل لأن اللينك فيه رقم الإصدار."""
    got = None
    if store.enabled():
        try:
            got = store.get_item_image(item_id)
        except Exception:  # noqa: BLE001
            got = None
    if not got:
        got = _image_memory.get(item_id)
    if not got:
        raise HTTPException(status_code=404, detail="مفيش صورة")
    mime, b64 = got
    try:
        raw = base64.b64decode(b64)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="الصورة مش سليمة")
    return Response(
        content=raw,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


def _item_public(item: dict) -> dict:
    image = ""
    if item.get("has_image"):
        image = f"/api/store/image/{item['id']}?v={item.get('image_version', '1')}"
    return {
        "id": item["id"],
        "title": item["title"],
        "desc": item.get("desc", ""),
        "image": image,
        "price": int(item.get("price", 0)),
        "kind": item.get("kind", "manual"),
        "stock_left": _stock_left(item),
    }


@app.get("/api/store")
def get_store(state=Depends(current_player)):
    state.setdefault("redemptions", [])
    return {
        "items": [_item_public(i) for i in store_items if i.get("visible", True)],
        "points": state["points"],
        "redemptions": state["redemptions"][:10],
    }


class RedeemIn(BaseModel):
    item_id: int


@app.post("/api/store/redeem")
def redeem(body: RedeemIn, state=Depends(current_player),
           x_telegram_init_data: str | None = Header(default=None)):
    """استبدال نقاط: النقاط بتتحجز على طول.

    - عنصر كود: أول كود متستخدمش بيتبعت للاعب على تليجرام على طول.
    - عنصر يدوي: الطلب بيفضل مستني موافقة الأدمن (رفض = رجوع النقاط).
    """
    global next_redemption_id
    _ensure_not_banned(state)
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked

    item = next((i for i in store_items if i["id"] == body.item_id), None)
    if not item or not item.get("visible", True):
        return {"ok": False, "error": "العنصر ده مش موجود"}

    uid = _uid_from_init_data(x_telegram_init_data) or DEMO_ID
    price = int(item.get("price", 0))
    if state["points"] < price:
        return {"ok": False, "error": "نقاطك مش كفاية للاستبدال ده"}
    if _stock_left(item) <= 0:
        return {"ok": False, "message": _message("store_out", item=item["title"]),
                "error": "خلص من المخزن"}

    state.setdefault("redemptions", [])
    state["points"] -= price

    rec = {
        "id": next_redemption_id,
        "item_id": item["id"],
        "item_title": item["title"],
        "user_id": uid,
        "user_name": state.get("name", ""),
        "points": price,
        "status": "pending",
        "code": "",
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "decided_at": "",
    }
    next_redemption_id += 1

    message = None
    if item.get("kind") == "code":
        for c in item.get("codes", []):
            if not c.get("used_by"):
                c["used_by"] = uid
                c["used_at"] = rec["at"]
                c["redemption_id"] = rec["id"]
                rec["code"] = c["code"]
                break
        rec["status"] = "delivered"
        rec["decided_at"] = rec["at"]
        message = _message("store_code", item=item["title"], code=rec["code"])
        _notify_player(uid, f"{message['title']}\n{message['text']}")
    else:
        if int(item.get("stock", -1)) > 0:
            item["stock"] = int(item["stock"]) - 1
        message = _message("store_pending", item=item["title"], N=price)
        _notify_player(uid, f"{message['title']}\n{message['text']}")

    state["redemptions"].insert(0, rec)
    _log(state, "store", f"استبدال «{item['title']}» بـ {price} نقطة", -price)
    _persist("store-redeem")
    return {
        "ok": True,
        "message": message,
        "points": state["points"],
        "request": rec,
        "code": rec["code"],
        "stock_left": _stock_left(item),
    }


# ---------------------------------------------------------------------------
# 3) لوحة الإدارة
# ---------------------------------------------------------------------------
admin_adjust_log: list[dict] = []


class AdjustIn(BaseModel):
    money: float = 0.0
    points: float = 0.0
    note: str = ""


@app.post("/api/admin/players/{pid}/adjust")
def admin_adjust_player(pid: str, body: AdjustIn, user=Depends(admin_user)):
    """الأدمن بيزوّد أو بيخصم فلوس ونقاط لأي لاعب، والتغيير بيتسجل باسمه."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    money = round(float(body.money or 0), 2)
    points = float(body.points or 0)
    if money == 0 and points == 0:
        return {"ok": False, "error": "اكتب مبلغ أو نقاط (بالسالب للخصم)"}
    before = {"balance": float(player.get("balance", 0)), "points": float(player.get("points", 0))}
    new_balance = round(before["balance"] + money, 2)
    new_points = before["points"] + points
    if new_balance < 0:
        return {"ok": False, "error": f"الرصيد مش هيكفي: معاه {before['balance']:.2f} جنيه"}
    if new_points < 0:
        return {"ok": False, "error": f"النقاط مش هتكفي: معاه {before['points']:.0f} نقطة"}
    player["balance"] = new_balance
    player["points"] = new_points
    if money > 0:
        player["total_earned"] = round(float(player.get("total_earned", 0)) + money, 2)
    entry = {
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "admin": str(user.get("id", "")),
        "admin_name": user.get("first_name") or user.get("username") or "",
        "player": pid,
        "player_name": player.get("name") or "",
        "money": money,
        "points": points,
        "before_balance": before["balance"],
        "before_points": before["points"],
        "after_balance": new_balance,
        "after_points": new_points,
        "note": (body.note or "").strip()[:120],
    }
    admin_adjust_log.insert(0, entry)
    del admin_adjust_log[300:]
    _persist("admin-adjust")
    return {"ok": True, "entry": entry,
            "player": {"id": pid, "name": player.get("name"), "balance": new_balance, "points": new_points}}


class BanIn(BaseModel):
    reason: str = ""


@app.post("/api/admin/players/{pid}/ban")
def admin_ban_player(pid: str, body: BanIn, user=Depends(admin_user)):
    """إيقاف لاعب بسبب مكتوب. السبب إجباري وبيتسجل في سجل التعديلات."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    reason = (body.reason or "").strip()
    if not reason:
        return {"ok": False, "error": "لازم تكتب سبب الإيقاف"}
    if _is_banned(player):
        return {"ok": False, "error": "اللاعب موقوف بالفعل"}
    player["ban"] = {"reason": reason[:160], "at": time.strftime("%Y-%m-%d %H:%M"),
                     "by": str(user.get("id", "")),
                     "by_name": user.get("first_name") or user.get("username") or ""}
    admin_adjust_log.insert(0, {
        "at": player["ban"]["at"], "kind": "ban",
        "admin": player["ban"]["by"], "admin_name": player["ban"]["by_name"],
        "player": pid, "player_name": player.get("name") or "",
        "money": 0, "points": 0,
        "before_balance": float(player.get("balance", 0)), "before_points": float(player.get("points", 0)),
        "after_balance": float(player.get("balance", 0)), "after_points": float(player.get("points", 0)),
        "note": f"إيقاف: {reason[:120]}",
    })
    del admin_adjust_log[300:]
    _persist("admin-ban")
    _notify_player(pid, f"⚠️ حسابك اتوقف.\nالسبب: {reason}")
    return {"ok": True, "ban": player["ban"]}


@app.post("/api/admin/players/{pid}/unban")
def admin_unban_player(pid: str, user=Depends(admin_user)):
    """فك الإيقاف، وبيتسجل هو كمان."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    if not _is_banned(player):
        return {"ok": False, "error": "اللاعب مش موقوف"}
    reason = str((player.get("ban") or {}).get("reason") or "")
    player.pop("ban", None)
    admin_adjust_log.insert(0, {
        "at": time.strftime("%Y-%m-%d %H:%M"), "kind": "unban",
        "admin": str(user.get("id", "")), "admin_name": user.get("first_name") or user.get("username") or "",
        "player": pid, "player_name": player.get("name") or "",
        "money": 0, "points": 0,
        "before_balance": float(player.get("balance", 0)), "before_points": float(player.get("points", 0)),
        "after_balance": float(player.get("balance", 0)), "after_points": float(player.get("points", 0)),
        "note": f"فك الإيقاف (كان: {reason[:100]})",
    })
    del admin_adjust_log[300:]
    _persist("admin-unban")
    _notify_player(pid, "✅ حسابك رجع يشتغل عادي.")
    return {"ok": True}


@app.get("/api/admin/config")
def admin_config(user=Depends(admin_user)):
    """إعدادات اللوحة. الوصول محكوم بـ admin_user."""
    total = sum(max(0, s["weight"]) for s in segments) or 1
    return {
        "state_error": _state_error,
        "settings": {k: v for k, v in settings.items() if k != "admin_password"},
        "segments": [{**s, "kind_text": KIND_TEXT.get(s["kind"], s["kind"]),
                      "percent": round(max(0, s["weight"]) / total * 100, 1)} for s in segments],
        "segment_palette": SEGMENT_PALETTE,
        "messages": messages,
        "message_kinds": MESSAGE_KINDS,
        "tasks": tasks,
        "players": [{"id": pid, "name": p["name"], "balance": p["balance"],
                     "points": p["points"], "spins_left": p["spins_left"], "invites": p["invites"],
                     "banned": _is_banned(p), "ban_reason": str((p.get("ban") or {}).get("reason") or "")}
                    for pid, p in list(players.items())[:10]],
        "me": {"id": str(user.get("id", "")), "name": user.get("first_name") or user.get("username") or ""},
        "channels": forced_channels,
        "channel_gate": channel_gate,
        "withdrawals": _all_withdrawals(),
        "store_items": [_admin_item(i) for i in store_items],
        "redemptions": _all_redemptions(),
        "admin_events": admin_events,
        "adjust_log": admin_adjust_log,
        "action_buttons": action_buttons,
        "bot": {"username": _bot_username(), "webhook": bot_state.get("url") or "",
                "invite_seen": len(invite_seen)},
    }


# ---------------------------------------------------------------------------
# 3.c) أزرار المكافآت اللي الأدمن بيضيفها
# ---------------------------------------------------------------------------
# كل زرار: اسم، نوع المكافأة (جنيه/نقاط)، المبلغ، لونه، ترتيبه، ظاهر ولا لأ،
# وحد الاستخدام. الحد بيتنفّذ على السيرفر بس، عشان العميل مايقدرش يكررها.
ACTION_LIMITS = ("daily", "once", "none")
DEFAULT_ACTION_COLOR = "#f5c75a"


def _action_limit_text(btn: dict) -> str:
    mode = btn.get("limit_mode") or "daily"
    if mode == "once":
        return "مرة واحدة"
    if mode == "none":
        return "من غير حد"
    return f"{int(btn.get('limit_count') or 1)} في اليوم"


def _player_action_buttons(player: dict, uid: str) -> list[dict]:
    """الأزرار اللي بتظهر للاعب، ومعاها لو يقدر يستخدمها دلوقتي."""
    today = time.strftime("%Y-%m-%d")
    claims = player.setdefault("action_claims", {})
    out = []
    for btn in sorted(action_buttons, key=lambda b: (b.get("order") or 0, b.get("id") or 0)):
        if not btn.get("visible", True):
            continue
        rec = claims.get(str(btn["id"])) or {"total": 0, "day": "", "day_count": 0}
        mode = btn.get("limit_mode") or "daily"
        can = True
        if mode == "once" and int(rec.get("total", 0)) >= 1:
            can = False
        if mode == "daily":
            used_today = int(rec.get("day_count", 0)) if rec.get("day") == today else 0
            can = used_today < max(1, int(btn.get("limit_count") or 1))
        out.append({
            "id": btn["id"],
            "label": btn.get("label") or "مكافأة",
            "kind": btn.get("kind") or "points",
            "amount": btn.get("amount") or 0,
            "color": btn.get("color") or DEFAULT_ACTION_COLOR,
            "can_claim": can,
            "limit_text": _action_limit_text(btn),
        })
    return out


class ActionClaim(BaseModel):
    button_id: int


@app.post("/api/action/claim")
def action_claim(body: ActionClaim, state=Depends(current_player), uid: str = Depends(current_uid)):
    """استخدام زرار مكافأة. الحد بيتحقق هنا، مش في المتصفح."""
    _ensure_not_banned(state)
    if not settings.get("action_buttons_live"):
        return {"ok": False, "error": "الأزرار دي لسه مش مفعّلة"}
    btn = next((b for b in action_buttons if int(b.get("id") or 0) == body.button_id), None)
    if not btn or not btn.get("visible", True):
        return {"ok": False, "error": "الزرار مش موجود"}
    today = time.strftime("%Y-%m-%d")
    rec = state.setdefault("action_claims", {}).setdefault(
        str(btn["id"]), {"total": 0, "day": "", "day_count": 0})
    mode = btn.get("limit_mode") or "daily"
    if mode == "once" and int(rec.get("total", 0)) >= 1:
        return {"ok": False, "error": "خدت المكافأة دي قبل كده"}
    if mode == "daily":
        if rec.get("day") != today:
            rec["day"] = today
            rec["day_count"] = 0
        limit = max(1, int(btn.get("limit_count") or 1))
        if int(rec.get("day_count", 0)) >= limit:
            return {"ok": False, "error": "خدت المكافأة دي النهاردة، تعالى بكره"}
    amount = float(btn.get("amount") or 0)
    kind = btn.get("kind") or "points"
    if kind == "cash":
        state["balance"] = round(float(state.get("balance", 0)) + amount, 2)
        state["total_earned"] = round(float(state.get("total_earned", 0)) + amount, 2)
        _log(state, "win", f"مكافأة «{btn.get('label')}»", amount)
    else:
        state["points"] = int(state.get("points", 0)) + int(amount)
        _log(state, "points", f"مكافأة «{btn.get('label')}»", amount)
    rec["total"] = int(rec.get("total", 0)) + 1
    if rec.get("day") == today:
        rec["day_count"] = int(rec.get("day_count", 0)) + 1
    else:
        rec["day"] = today
        rec["day_count"] = 1
    _persist("action-claim")
    return {
        "ok": True,
        "kind": kind,
        "amount": amount,
        "balance": state.get("balance"),
        "points": state.get("points"),
        "buttons": _player_action_buttons(state, uid),
    }


class ActionButtonIn(BaseModel):
    label: str
    kind: Literal["cash", "points"] = "points"
    amount: float = 1
    color: str = DEFAULT_ACTION_COLOR
    order: int = 0
    visible: bool = True
    limit_mode: Literal["daily", "once", "none"] = "daily"
    limit_count: int = 1


@app.post("/api/admin/action-buttons")
def admin_action_button_add(body: ActionButtonIn, user=Depends(admin_user)):
    global next_action_id
    if body.kind not in ("cash", "points"):
        return {"ok": False, "error": "نوع المكافأة مش معروف"}
    btn = {
        "id": next_action_id,
        "label": body.label.strip() or "مكافأة",
        "kind": body.kind,
        "amount": max(0, float(body.amount)),
        "color": (body.color or DEFAULT_ACTION_COLOR).strip(),
        "order": int(body.order),
        "visible": bool(body.visible),
        "limit_mode": body.limit_mode if body.limit_mode in ACTION_LIMITS else "daily",
        "limit_count": max(1, int(body.limit_count)),
    }
    action_buttons.append(btn)
    next_action_id += 1
    _persist("admin-action-add")
    return {"ok": True, "button": btn, "action_buttons": action_buttons}


class ActionButtonUpdate(ActionButtonIn):
    id: int


@app.post("/api/admin/action-buttons/update")
def admin_action_button_update(body: ActionButtonUpdate, user=Depends(admin_user)):
    btn = next((b for b in action_buttons if int(b.get("id") or 0) == body.id), None)
    if not btn:
        return {"ok": False, "error": "الزرار مش موجود"}
    btn.update({
        "label": body.label.strip() or btn.get("label"),
        "kind": body.kind if body.kind in ("cash", "points") else btn.get("kind"),
        "amount": max(0, float(body.amount)),
        "color": (body.color or btn.get("color") or DEFAULT_ACTION_COLOR).strip(),
        "order": int(body.order),
        "visible": bool(body.visible),
        "limit_mode": body.limit_mode if body.limit_mode in ACTION_LIMITS else btn.get("limit_mode"),
        "limit_count": max(1, int(body.limit_count)),
    })
    _persist("admin-action-update")
    return {"ok": True, "button": btn, "action_buttons": action_buttons}


class ActionButtonId(BaseModel):
    id: int


@app.post("/api/admin/action-buttons/delete")
def admin_action_button_delete(body: ActionButtonId, user=Depends(admin_user)):
    before = len(action_buttons)
    action_buttons[:] = [b for b in action_buttons if int(b.get("id") or 0) != body.id]
    if len(action_buttons) == before:
        return {"ok": False, "error": "الزرار مش موجود"}
    for p in players.values():
        (p.get("action_claims") or {}).pop(str(body.id), None)
    _persist("admin-action-delete")
    return {"ok": True, "action_buttons": action_buttons}


class AdminSettings(BaseModel):
    invites_per_spin: int
    min_withdraw: float
    double_max_bonus: int = 100
    invite_daily_cap: int = 20
    sound_tap: bool = True
    sound_spin: bool = True
    action_buttons_live: bool = False
    welcome_text: str = ""


@app.post("/api/admin/settings")
def admin_settings(body: AdminSettings, user=Depends(admin_user)):
    settings["invites_per_spin"] = max(1, body.invites_per_spin)
    settings["min_withdraw"] = max(1, body.min_withdraw)
    settings["double_max_bonus"] = max(1, body.double_max_bonus)
    settings["invite_daily_cap"] = max(1, body.invite_daily_cap)
    settings["sound_tap"] = bool(body.sound_tap)
    settings["sound_spin"] = bool(body.sound_spin)
    settings["action_buttons_live"] = bool(body.action_buttons_live)
    if body.welcome_text.strip():
        settings["welcome_text"] = body.welcome_text.strip()
    _persist("admin-settings")
    return {"ok": True, "settings": {k: v for k, v in settings.items() if k != "admin_password"}}


class SegmentIn(BaseModel):
    label: str
    kind: Literal["cash", "points", "spin", "nothing", "double"] = "cash"
    value: float
    weight: float
    color: str = ""


class SegmentsIn(BaseModel):
    segments: list[SegmentIn]


@app.post("/api/admin/segments")
def admin_segments(body: SegmentsIn, user=Depends(admin_user)):
    """تعريف العجلة من اللوحة: إضافة/تعديل/حذف قطاع، والنوع والقيمة والوزن."""
    global segments
    if len(body.segments) < 2:
        return {"ok": False, "error": "لازم يكون فيه قطاعين على الأقل"}
    if len(body.segments) > 16:
        return {"ok": False, "error": "أقصى عدد قطاعات 16"}
    total = sum(max(0.0, float(x.weight)) for x in body.segments)
    if total <= 0:
        return {"ok": False, "error": "مجموع الأوزان لازم يكون أكبر من صفر"}
    segments = [
        {
            "label": x.label.strip() or "جايزة",
            "kind": x.kind if x.kind in ("cash", "points", "spin", "nothing", "double") else "cash",
            "value": max(0.0, float(x.value)),
            "weight": max(0.0, float(x.weight)),
            "color": _clean_color(x.color, _default_color_for(i, x.kind)),
        }
        for i, x in enumerate(body.segments)
    ]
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


class ChannelIn(BaseModel):
    chat: str
    title: str = ""
    kind: Literal["verified", "open"] = "verified"


@app.post("/api/admin/channels")
def admin_add_channel(body: ChannelIn, user=Depends(admin_user)):
    """إضافة قناة اشتراك إجباري: @username أو رقم القناة.

    kind = verified → البوت بيتأكد من الاشتراك بـ getChatMember (لازم يكون أدمن)
    kind = open     → التطبيق بيعرض زرار اشتراك وبس، من غير أي تحقق
    """
    global next_channel_id
    chat = _channel_ref(body.chat)
    if not chat:
        raise HTTPException(status_code=400, detail="اكتب @اسم القناة أو رقمها")
    if any(c["chat"].lower() == chat.lower() for c in forced_channels):
        raise HTTPException(status_code=400, detail="القناة دي مضافة خلاص")
    forced_channels.append({
        "id": next_channel_id,
        "chat": chat,
        "title": (body.title or "").strip() or chat,
        "kind": body.kind,
    })
    next_channel_id += 1
    _persist("admin-channel-add")
    return {"ok": True, "channels": forced_channels}


@app.delete("/api/admin/channels/{channel_id}")
def admin_delete_channel(channel_id: int, user=Depends(admin_user)):
    for i, ch in enumerate(forced_channels):
        if ch["id"] == channel_id:
            forced_channels.pop(i)
            _CHANNEL_CACHE.clear()
            _persist("admin-channel-del")
            return {"ok": True, "channels": forced_channels}
    raise HTTPException(status_code=404, detail="القناة مش موجودة")


class GateIn(BaseModel):
    enabled: bool


@app.post("/api/admin/channel-gate")
def admin_channel_gate(body: GateIn, user=Depends(admin_user)):
    """فتح/قفل شرط الاشتراك في القنوات."""
    channel_gate["enabled"] = bool(body.enabled)
    _persist("admin-channel-gate")
    return {"ok": True, "channel_gate": channel_gate}


# ---------------------------------------------------------------------------
# 3.b) إدارة طلبات السحب
# ---------------------------------------------------------------------------
class WithdrawDecision(BaseModel):
    action: Literal["approve", "paid", "reject"] = "approve"
    reason: str = ""          # سبب الرفض اللي بيكتبه الأدمن


def _withdraw_message(kind: str, w: dict, reason: str = "") -> dict:
    """رسالة السحب من بيانات الطلب نفسه، مش من نص ثابت."""
    amount = f"{float(w.get('amount') or 0):.2f}"
    return _message(
        kind,
        amount=amount,
        method=w.get("method") or "-",
        address=w.get("phone") or "-",
        reason=reason or "مفيش سبب مكتوب",
        # قسم الشكاوى لسه مش موجود، فبنقول له يكلم الأدمن بدل ما نحيله لحاجة مش موجودة
        help="لو حصلت أي مشكلة في السحب، كلم الأدمن.",
    )


@app.post("/api/admin/withdrawals/{wid}/decision")
def admin_withdraw_decision(wid: int, body: WithdrawDecision, user=Depends(admin_user)):
    """قرار الأدمن على طلب سحب. الدفع نفسه بيحصل بره التطبيق — هنا بنسجل بس."""
    for pid, player in players.items():
        for w in player.get("withdrawals", []):
            if w["id"] != wid:
                continue
            if w["status"] in ("paid", "rejected"):
                return {"ok": False, "error": "الطلب ده اتقفل خلاص"}
            if body.action == "approve":
                w["status"] = "approved"
                m = _withdraw_message("withdraw_accepted", w)
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            elif body.action == "paid":
                w["status"] = "paid"
            elif body.action == "reject":
                w["status"] = "rejected"
                player["balance"] = round(player["balance"] + w["amount"], 2)
                _log(player, "withdraw", f"طلب سحب {w['amount']:g} جنيه اترفض — رجع للرصيد", w["amount"])
                m = _withdraw_message("withdraw_rejected", w, reason=(body.reason or "").strip())
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            w["decided_at"] = time.strftime("%Y-%m-%d %H:%M")
            if body.reason:
                w["reason"] = body.reason.strip()
            if body.action == "paid":
                m = _message("withdraw_paid", amount=f"{w['amount']:g}")
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            _persist("admin-withdraw")
            return {"ok": True, "withdrawal": w, "balance": player["balance"]}
    raise HTTPException(status_code=404, detail="الطلب مش موجود")


# ---------------------------------------------------------------------------
# 3.c) إدارة المتجر (عناصر + طلبات استبدال)
# ---------------------------------------------------------------------------
def _mask_code(code: str) -> str:
    """الكود مش بيظهر كامل في اللوحة بعد ما يتخزن."""
    code = code or ""
    if len(code) <= 4:
        return "•" * len(code)
    return "•" * (len(code) - 4) + code[-4:]


def _admin_item(item: dict) -> dict:
    codes = item.get("codes", [])
    data = {k: v for k, v in item.items() if k not in ("codes", "image")}
    if item.get("has_image"):
        data["image_url"] = f"/api/store/image/{item['id']}?v={item.get('image_version', '1')}"
    data["codes_left"] = _stock_left(item)
    data["codes_total"] = len(codes)
    data["codes_preview"] = [
        {"masked": _mask_code(c.get("code", "")), "used": bool(c.get("used_by")), "at": c.get("used_at", "")}
        for c in codes[:30]
    ]
    return data


def _all_withdrawals() -> list[dict]:
    out = []
    for pid, player in players.items():
        for w in player.get("withdrawals", []):
            out.append({**w, "user_id": pid, "user_name": player.get("name", "")})
    out.sort(key=lambda x: x["id"], reverse=True)
    return out[:50]


def _all_redemptions() -> list[dict]:
    out = []
    for pid, player in players.items():
        for r in player.get("redemptions", []):
            out.append({**r, "user_id": pid, "user_name": player.get("name", "")})
    out.sort(key=lambda x: x["id"], reverse=True)
    return out[:50]


class ItemIn(BaseModel):
    title: str
    desc: str = ""
    image: str = ""
    price: int = 100
    kind: Literal["code", "manual"] = "manual"
    stock: int = -1
    codes: str = ""


@app.post("/api/admin/store/items")
def admin_add_item(body: ItemIn, user=Depends(admin_user)):
    """إضافة عنصر للمتجر. لو نوعه كود: الأكواد بتتلزق سطر لكل كود."""
    global next_item_id
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="اكتب اسم العنصر")
    image = (body.image or "").strip()
    if len(image) > MAX_IMAGE_CHARS:
        raise HTTPException(status_code=400, detail="الصورة كبيرة — صوّرها تاني أو صغّرها")
    codes = []
    if body.kind == "code":
        codes = [c.strip() for c in (body.codes or "").splitlines() if c.strip()]
        if not codes:
            raise HTTPException(status_code=400, detail="لازم تلزق الأكواد، كود في كل سطر")
    item = {
        "id": next_item_id,
        "title": title,
        "desc": (body.desc or "").strip(),
        "has_image": False,
        "image_version": "",
        "price": max(1, int(body.price)),
        "kind": body.kind,
        "stock": int(body.stock),
        "visible": True,
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
        "codes": [{"code": c, "used_by": None, "used_at": "", "redemption_id": None} for c in codes],
    }
    next_item_id += 1
    store_items.append(item)
    if image:
        version = _save_item_image(item["id"], image)
        if version:
            item["has_image"] = True
            item["image_version"] = version
    _persist("admin-item-add")
    return {"ok": True, "item": _admin_item(item)}


class ItemPatch(BaseModel):
    title: str | None = None
    desc: str | None = None
    image: str | None = None
    price: int | None = None
    stock: int | None = None
    visible: bool | None = None
    add_codes: str = ""


@app.patch("/api/admin/store/items/{item_id}")
def admin_edit_item(item_id: int, body: ItemPatch, user=Depends(admin_user)):
    item = next((i for i in store_items if i["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="العنصر مش موجود")
    if body.title is not None and body.title.strip():
        item["title"] = body.title.strip()
    if body.desc is not None:
        item["desc"] = body.desc.strip()
    if body.image is not None and body.image.strip():
        if len(body.image) > MAX_IMAGE_CHARS:
            raise HTTPException(status_code=400, detail="الصورة كبيرة")
        version = _save_item_image(item["id"], body.image)
        if version:
            item["has_image"] = True
            item["image_version"] = version
    if body.price is not None:
        item["price"] = max(1, int(body.price))
    if body.stock is not None:
        item["stock"] = int(body.stock)
    if body.visible is not None:
        item["visible"] = bool(body.visible)
    if body.add_codes:
        new_codes = [c.strip() for c in body.add_codes.splitlines() if c.strip()]
        existing = {c["code"] for c in item.get("codes", [])}
        for c in new_codes:
            if c not in existing:
                item.setdefault("codes", []).append({"code": c, "used_by": None, "used_at": "", "redemption_id": None})
    _persist("admin-item-edit")
    return {"ok": True, "item": _admin_item(item)}


@app.delete("/api/admin/store/items/{item_id}")
def admin_delete_item(item_id: int, user=Depends(admin_user)):
    for i, item in enumerate(store_items):
        if item["id"] == item_id:
            store_items.pop(i)
            _drop_item_image(item_id)
            _persist("admin-item-del")
            return {"ok": True, "items": [_admin_item(x) for x in store_items]}
    raise HTTPException(status_code=404, detail="العنصر مش موجود")


class RedeemDecision(BaseModel):
    action: Literal["approve", "deliver", "reject"] = "approve"


@app.post("/api/admin/store/redemptions/{rid}/decision")
def admin_redeem_decision(rid: int, body: RedeemDecision, user=Depends(admin_user)):
    """قرار الأدمن على طلب استبدال. الرفض بيرجّع النقاط."""
    for pid, player in players.items():
        for r in player.get("redemptions", []):
            if r["id"] != rid:
                continue
            if r["status"] == "rejected":
                return {"ok": False, "error": "الطلب ده اترفض خلاص"}
            if body.action == "reject":
                r["status"] = "rejected"
                player["points"] += r["points"]
                _log(player, "store", f"طلب «{r['item_title']}» اترفض — رجعت {r['points']} نقطة", r["points"])
                m = _message("store_rejected", item=r["item_title"], N=r["points"])
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            elif body.action == "approve":
                r["status"] = "approved"
            else:
                r["status"] = "delivered"
                m = _message("store_delivered", item=r["item_title"])
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            r["decided_at"] = time.strftime("%Y-%m-%d %H:%M")
            _persist("admin-redeem")
            return {"ok": True, "redemption": r, "points": player["points"]}
    raise HTTPException(status_code=404, detail="الطلب مش موجود")


class NewTask(BaseModel):
    title: str
    type: Literal["subscribe", "download", "interact", "proof"] = "interact"
    reward_kind: Literal["spin", "money", "points"] = "spin"
    reward_value: float = 1
    channel: str = ""          # لمهام الاشتراك بس


@app.post("/api/admin/tasks")
def admin_add_task(body: NewTask, user=Depends(admin_user)):
    global next_task_id
    if not body.title.strip():
        return {"ok": False, "error": "اكتب اسم المهمة"}
    if body.type == "subscribe" and not (body.channel or "").strip():
        return {"ok": False, "error": "مهمة الاشتراك محتاجة قناة (@username أو رقمها)"}
    task = {
        "id": next_task_id,
        "title": body.title.strip(),
        "type": body.type,
        "reward_kind": body.reward_kind,
        "reward_value": body.reward_value,
        "done": False,
    }
    if body.type == "subscribe":
        task["channel"] = _channel_ref(body.channel)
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
    if _state_error:
        return JSONResponse(status_code=503, content={"ok": False, "state_load": "failed"})
    return {"ok": True, "state_load": "ok"}


@app.get("/static/{name}")
def static_file(name: str):
    """بنقدّم ملفات الواجهة من فولدر المشروع، وبس الملفات المسموح بيها."""
    if name not in ASSETS:
        raise HTTPException(status_code=404, detail="مش موجود")
    return FileResponse(STATIC_DIR / name)


@app.on_event("startup")
async def on_startup():
    """أول ما السيرفر يقوم: نحمّل الحالة المحفوظة ونشغّل دورة النسخ."""
    if store.enabled():
        _load_state()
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
عجلة الحظ — ميني أب بعجلة مكافآت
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
import base64
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import requests

import store

app = FastAPI(title="عجلة الحظ")

# مسار فولدر static بالنسبة للملف نفسه (عشان يشتغل على أي استضافة)
BASE_DIR = Path(__file__).resolve().parent

# ملفات الواجهة في public/static. على Vercel الـ CDN بيقدّمها على طول،
# ومحليًا (أو على أي استضافة تانية) السيرفر بيقدّمها من نفس المكان.
STATIC_DIR = BASE_DIR / "public" / "static"
ASSETS = {"index.html", "admin.html", "app.js", "admin.js", "style.css", "admin.css", "tap.mp3", "spin.mp3"}

# توكن البوت بييجي من متغيّر البيئة بس (على Render: Settings → Environment).
# لو مش موجود، التطبيق بيشتغل بوضع تجريبي بلاعب واحد عشان المعاينة.
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
# عنوان التطبيق اللي أزرار البوت بتفتحه، واسم البوت اللي بيتبني منه لينك الدعوة
APP_URL = (os.environ.get("PUBLIC_APP_URL") or "https://shaghana-wheel.vercel.app").rstrip("/")
BOT_USERNAME_FALLBACK = os.environ.get("BOT_USERNAME", "ShaghanaRewardsBot").strip()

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
    "double_max_bonus": 100,    # أقصى زيادة من جايزة الدبل (نقطة) — سقف يحمي اقتصاد النقاط
    "sound_tap": True,          # صوت الدوسة
    "sound_spin": True,         # صوت العجلة وهي بتلف
    "action_buttons_live": False,  # أزرار المكافآت في شاشة اللاعب (مقفولة لحد ما تتظبط)
    "welcome_text": (
        "أهلاً بيك في عجلة الحظ 🎡\n\n"
        "• لف العجلة واكسب جنيه ونقاط\n"
        "• اعزم أصحابك — كل ٣ دعوات موثّقة بتفتحلك لفة زيادة\n"
        "• اجمع نقاطك من المتجر، واطلب سحب أرباحك من المحفظة\n\n"
        "يلا نبدأ 👇"
    ),
    "invite_daily_cap": 20,     # أقصى عدد دعوات بتتحسب للاعب في اليوم
    "bot_name": "عجلة الحظ",     # اسم البوت الظاهر في تليجرام
    # صورة البوت بتتحط بس لما الصورة النهائية تكون جاهزة (الملف static/bot-photo.png)
    "bot_photo_ready": False,
    "welcome_v2": False,        # تصليح نص الترحيب المحفوظ مرة واحدة
    "welcome_v3": False,        # شيل وعد اللفات المجانية من النص المحفوظ
    "min_withdraw": 20,         # أقل مبلغ للسحب
}

# الرسائل اللي بتظهر للاعب. {prize} بتتبدل باسم الجايزة.
MESSAGE_KINDS = [
    "win", "points", "double", "nothing", "invite", "no_spins",
    "withdraw_paid", "withdraw_rejected",
    "store_pending", "store_code", "store_delivered", "store_rejected", "store_out",
    "invite_join", "invite_join_spin", "withdraw_accepted",
]
messages = {
    "win":      {"title": "مبروك", "text": "طلع لك: {prize}"},
    "points":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "double":   {"title": "مبروك", "text": "طلع لك: {prize}"},
    "nothing":  {"title": "حظ أوفر", "text": "المرة الجاية تبقى أحسن"},
    "invite":   {"title": "خدت لفة", "text": "كمّلت دعواتك الموثّقة — لفة زيادة في العجلة"},
    "no_spins": {"title": "مش دلوقتي", "text": "خلصت لفاتك، سجّل دعوات أو خلّص مهمة"},
    "withdraw_paid":     {"title": "تم الدفع", "text": "طلب سحب {amount} جنيه اتدفع. شكرًا ليك."},
    "withdraw_rejected": {"title": "❌ طلب السحب اترفض", "text": "💰 المبلغ: {amount} جنيه\n📱 الطريقة: {method}\n📍 العنوان: {address}\n📝 السبب: {reason}\n✅ المبلغ رجع لرصيدك."},
    "withdraw_accepted": {"title": "✅ تم قبول طلب السحب", "text": "💰 المبلغ: {amount} جنيه\n📱 الطريقة: {method}\n📍 العنوان: {address}\n📝 طلب سحب {amount} جنيه\n⚠️ {help}"},
    "store_pending":   {"title": "تم الطلب", "text": "طلبك «{item}» اتسجل، و{N} نقطة محفوظة لحد ما يتوافق عليه."},
    "store_code":      {"title": "الكود بتاعك", "text": "كود «{item}»: {code}"},
    "store_delivered": {"title": "تم التسليم", "text": "طلب «{item}» اتسلّم."},
    "store_rejected":  {"title": "طلب مرفوض", "text": "طلب «{item}» ماتوافقش عليه، و{N} نقطة رجعتلك."},
    "store_out":       {"title": "خلص", "text": "«{item}» خلص من المخزن."},
    "invite_join":     {"title": "دعوة جديدة", "text": "دعوة جديدة! انضم عبر رابطك {name} — فاضل {n} دعوة للفة الجاية."},
    "invite_join_spin": {"title": "مبروك، لفة زيادة", "text": "دعوة جديدة! انضم عبر رابطك {name} — وكمّلت دعواتك، خدت لفة زيادة 🎉"},
}

# ---------------------------------------------------------------------------
# 1.c) قنوات الاشتراك الإجباري
# ---------------------------------------------------------------------------
# اللاعب لازم يكون مشترك في القنوات دي قبل ما يلف. القنوات نفسها بتتحفظ
# مع باقي الحالة في قاعدة البيانات، فبتفضل موجودة بعد أي restart.

channel_gate = {"enabled": False}
forced_channels: list[dict] = []
next_channel_id = 1

# ---------------------------------------------------------------------------
# 1.d) المتجر: استبدال النقاط بحاجات (كود جاهز أو طلب يدوي)
# ---------------------------------------------------------------------------
# كل عنصر: {id, title, desc, image, price, kind, stock, codes, visible}
#   kind = "code"   → codes قائمة أكواد، وكل استبدال بياخد أول كود متستخدمش
#   kind = "manual" → stock عدد محدود (أو -1 = مفتوح)، والأدمن هو اللي بيجهزه
store_items: list[dict] = []
action_buttons: list[dict] = []      # أزرار المكافآت اللي الأدمن بيضيفها
next_action_id = 1
redemptions: list[dict] = []
next_item_id = 1
next_redemption_id = 1
next_withdrawal_id = 1
MAX_IMAGE_CHARS = 400_000  # صورة مضغوطة من المتصفح (base64) — بتتخزن في قاعدة البيانات
_CHANNEL_CACHE: dict[str, float] = {}
CHANNEL_CACHE_SECONDS = 0  # مفيش كاش: القناة الإجبارية بتتفحص من تليجرام كل مرة

# الجوايز: كل قطاع له اسم وقيمة ووزن (احتمال ظهوره).
# القيمة معناها: cash = جنيه، points = نقاط، double = نسبة زيادة %، nothing = مفيش.
segments = [
    {"label": "5 جنيه",     "kind": "cash",    "value": 5,   "weight": 30,    "color": "#1F9D5A"},
    {"label": "5 جنيه",     "kind": "cash",    "value": 5,   "weight": 28,    "color": "#FFC53D"},
    {"label": "20 جنيه",    "kind": "cash",    "value": 20,  "weight": 12,    "color": "#C9A227"},
    {"label": "20 جنيه",    "kind": "cash",    "value": 20,  "weight": 6,     "color": "#F2802B"},
    {"label": "50 جنيه",    "kind": "cash",    "value": 50,  "weight": 2,     "color": "#C6362E"},
    {"label": "500 جنيه",   "kind": "cash",    "value": 500, "weight": 0.15,  "color": "#6FD08C"},
    {"label": "لفة إضافية",  "kind": "spin",    "value": 1,   "weight": 1,     "color": "#3E6BE0"},
    {"label": "حظ أوفر",     "kind": "nothing", "value": 0,   "weight": 20.85, "color": "#17171B"},
]

# لوحة الألوان اللي بتتعرض في اللوحة جنب كل قطاع.
SEGMENT_PALETTE = [
    {"name": "أصفر", "hex": "#FFC53D"},
    {"name": "أخضر", "hex": "#1F9D5A"},
    {"name": "أسود", "hex": "#17171B"},
    {"name": "برتقاني", "hex": "#F2802B"},
    {"name": "أحمر", "hex": "#C6362E"},
    {"name": "وردي", "hex": "#E85D9E"},
    {"name": "دهبي", "hex": "#C9A227"},
    {"name": "أخضر فاتح", "hex": "#6FD08C"},
    {"name": "أزرق", "hex": "#3E6BE0"},
    {"name": "بنفسجي", "hex": "#7A5AE0"},
    {"name": "تركواز", "hex": "#2BB3A3"},
    {"name": "لبني", "hex": "#35B7D6"},
]
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _clean_color(value, fallback: str = "#1F9D5A") -> str:
    """أي لون مش hex سليم بيترجع للاحتياطي — الحفظ مبيقعش بسبب لون."""
    v = str(value or "").strip()
    if _HEX_RE.match(v):
        return v.upper()
    return fallback


_KIND_COLORS = {"nothing": "#17171B", "spin": "#3E6BE0"}
_CASH_CYCLE = ["#1F9D5A", "#FFC53D", "#C9A227", "#F2802B", "#C6362E", "#6FD08C"]


def _default_color_for(i: int, kind: str = "") -> str:
    """لون احتياطي منطقي: الأسود لحظ أوفر، الأزرق للفة، ودورة دافية للفلوس."""
    if kind in _KIND_COLORS:
        return _KIND_COLORS[kind]
    return _CASH_CYCLE[i % len(_CASH_CYCLE)]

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


TASK_TYPES = ("subscribe", "download", "interact", "proof")
PROOF_MAX_ATTEMPTS = 2          # محاولة + إعادة واحدة، وبعدها بيتقفل لحد ما الأدمن يفتحه


def _task_state(player: dict) -> dict:
    return player.setdefault("task_state", {})


def _task_rec(player: dict, task_id: int) -> dict:
    st = _task_state(player)
    return st.setdefault(str(task_id), {"status": "open", "attempts": 0, "at": "", "reason": ""})


def _player_task(task: dict, player: dict) -> dict:
    """المهمة زي ما بتظهر للاعب: ومعاها حالته هو فيها."""
    rec = _task_rec(player, task["id"])
    out = {**task, "status": rec.get("status") or "open",
           "done": rec.get("status") == "done",
           "attempts": int(rec.get("attempts", 0)),
           "reason": rec.get("reason") or ""}
    if task.get("type") == "subscribe" and task.get("channel"):
        out["link"] = _channel_link(task["channel"])
        out["channel"] = task["channel"]
    return out


def _task_reward(player: dict, task: dict) -> None:
    """صرف مكافأة مهمة مرة واحدة (النداء بيكون بعد التحقق بس)."""
    kind = task.get("reward_kind")
    value = task.get("reward_value") or 0
    if kind == "spin":
        player["spins_left"] = int(player.get("spins_left", 0)) + int(value)
        _log(player, "spin", f"خلصت «{task['title']}» +{value} لفة", 0)
    elif kind == "money":
        player["balance"] = round(float(player.get("balance", 0)) + float(value), 2)
        player["total_earned"] = round(float(player.get("total_earned", 0)) + float(value), 2)
        _log(player, "win", f"خلصت «{task['title']}»", value)
    else:
        player["points"] = int(player.get("points", 0)) + int(value)
        _log(player, "points", f"خلصت «{task['title']}» +{value} نقطة", value)


def new_player(name: str = "لاعب") -> dict:
    """حالة لاعب جديد."""
    return {
        "name": name,
        # اللاعب الجديد بيبدأ من صفر: رصيد ونقاط ولفات
        "balance": 0,
        "points": 0,
        "spins_left": 0,
        "invites": 0,
        "total_earned": 0,
        "invite_log": [],
        "history": [],
        "withdrawals": [],
        "redemptions": [],
    }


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
        "forced_channels": forced_channels,
        "channel_gate": channel_gate,
        "next_channel_id": next_channel_id,
        "store_items": store_items,
        "redemptions": redemptions,
        "next_item_id": next_item_id,
        "next_redemption_id": next_redemption_id,
        "next_withdrawal_id": next_withdrawal_id,
        "admin_adjust_log": admin_adjust_log,
        "bot": bot_state,
        "invite_seen": invite_seen,
        "pending_invites": pending_invites,
        "proofs": proofs,
        "next_proof_id": next_proof_id,
        "action_buttons": action_buttons,
        "proofs": [dict(x, image_url=f"/api/proof/image/{x['id']}") for x in proofs[-200:]],
        "next_action_id": next_action_id,
    }


_segments_migrated = False
_renamed_v1 = False
_cash_wheel_v1 = False


def _migrate_cash_wheel() -> bool:
    """ترقية لمرة واحدة: العجلة بقت جوايز فلوس بدل النقاط.

    بتشتغل بس لو المحفوظ عنده لسه فيه قطاعات نقاط/دبل/حظ أوفر، عشان ماتلغيش
    أي تعديل بيعمله بعد كده.
    """
    global _cash_wheel_v1
    if _cash_wheel_v1:
        return False
    _cash_wheel_v1 = True
    kinds = {str(x.get("kind") or "") for x in segments}
    if "spin" in kinds:
        return False
    for i, seg in enumerate(segments):
        if i < len(DEFAULT_CASH_SEGMENTS):
            segments[i] = dict(DEFAULT_CASH_SEGMENTS[i])
    return True


DEFAULT_CASH_SEGMENTS = [
    {"label": "5 جنيه", "kind": "cash", "value": 5, "weight": 30, "color": "#1F9D5A"},
    {"label": "5 جنيه", "kind": "cash", "value": 5, "weight": 28, "color": "#FFC53D"},
    {"label": "20 جنيه", "kind": "cash", "value": 20, "weight": 12, "color": "#C9A227"},
    {"label": "20 جنيه", "kind": "cash", "value": 20, "weight": 6, "color": "#F2802B"},
    {"label": "50 جنيه", "kind": "cash", "value": 50, "weight": 2, "color": "#C6362E"},
    {"label": "500 جنيه", "kind": "cash", "value": 500, "weight": 0.15, "color": "#6FD08C"},
    {"label": "لفة إضافية", "kind": "spin", "value": 1, "weight": 1, "color": "#3E6BE0"},
    {"label": "حظ أوفر", "kind": "nothing", "value": 0, "weight": 20.85, "color": "#17171B"},
]


def _migrate_welcome_v2() -> bool:
    """تصليح نص الترحيب المحفوظ مرة واحدة.

    الترقية القديمة بدّلت «شغلانة» بـ«عجلة الحظ» جوّه جملة كانت أصلاً فيها
    كلمة «عجلة»، فطلع «عجلة عجلة الحظ». وبنضيف «موثّقة» للدعوات (الدعوة مش
    بتتحسب غير بعد خطوة الاشتراك)، وبنخلي السحب طلب مش سحب مباشر.
    """
    if settings.get("welcome_v2"):
        return False
    settings["welcome_v2"] = True
    text = str(settings.get("welcome_text") or "")
    if not text:
        return True
    fixed = (text.replace("عجلة عجلة الحظ", "عجلة الحظ")
                 .replace("كل ٣ دعوات بتفتحلك", "كل ٣ دعوات موثّقة بتفتحلك")
                 .replace("واسحب فلوسك من المحفظة", "واطلب سحب أرباحك من المحفظة"))
    if fixed != text:
        settings["welcome_text"] = fixed
        print("[store] نص الترحيب اتصحح", flush=True)
    return True


def _migrate_welcome_v3() -> bool:
    """شيل وعد «٥ لفات مجاناً» من نص الترحيب المحفوظ مرة واحدة.

    اللاعبين الجدد بقوا يبدأوا من صفر، فالوعد ده مابقاش صح.
    """
    if settings.get("welcome_v3"):
        return False
    settings["welcome_v3"] = True
    text = str(settings.get("welcome_text") or "")
    if not text:
        return True
    kept = [ln for ln in text.split("\n") if "لفات مجاناً" not in ln and "لفات مجانا" not in ln]
    fixed = "\n".join(kept)
    while "\n\n\n" in fixed:
        fixed = fixed.replace("\n\n\n", "\n\n")
    fixed = fixed.strip()
    if fixed != text.strip():
        settings["welcome_text"] = fixed
        print("[store] وعد اللفات المجانية اتشال من نص الترحيب", flush=True)
    return True


def _migrate_segment_colors() -> bool:
    """ترقية لمرة واحدة: كل قطاع بياخد لون. بعد كده أي تعديل من اللوحة بيفضل زي ما هو."""
    changed = False
    for i, seg in enumerate(segments):
        if not _HEX_RE.match(str(seg.get("color") or "")):
            seg["color"] = _default_color_for(i, str(seg.get("kind") or ""))
            changed = True
    return changed


def _migrate_rename() -> bool:
    """ترقية لمرة واحدة: اسم اللعبة بقى «عجلة الحظ»، فبنغيّر النص المحفوظ عنده."""
    global _renamed_v1
    if _renamed_v1:
        return False
    _renamed_v1 = True
    changed = False
    text = str(settings.get("welcome_text") or "")
    if "شغلانة" in text:
        settings["welcome_text"] = text.replace("شغلانة", "عجلة الحظ")
        changed = True
    return changed


def _migrate_segments() -> bool:
    """ترقية لمرة واحدة: جايزة الدبل كانت بتدّي 10% بس واسمها «دبل».
    دلوقتي بقت دبل حقيقي (100%) وبسقف من الإعدادات، فالاسم بقى مطابق للمكسب."""
    changed = False
    for seg in segments:
        if seg.get("kind") == "double" and float(seg.get("value") or 0) <= 20:
            seg["value"] = 100
            if str(seg.get("label") or "").strip() in ("دبل", "دبل النقاط"):
                seg["label"] = "دبل النقاط"
            changed = True
    return changed


def _apply(data: dict) -> bool:
    """رجوع الحالة من صورة محفوظة (بعد restart أو restore)."""
    global segments, tasks, next_task_id, store_items, redemptions, next_item_id, next_redemption_id, next_withdrawal_id
    global next_channel_id, _segments_migrated, next_action_id, next_proof_id
    if not isinstance(data, dict):
        return False
    # صورة محفوظة من غير لاعبين ولا إعدادات معناها إنها مش سليمة، مش "حالة فاضية"
    if not any(isinstance(data.get(k), (dict, list)) for k in ("players", "settings", "segments")):
        return False
    for key, value in (data.get("settings") or {}).items():
        if key in settings and key != "admin_password":
            settings[key] = value
    if isinstance(data.get("segments"), list):
        # بنقبل العجلة المحفوظة مهما كان عدد قطاعاتها (من 2 لـ 16).
        # الشرط القديم كان لازم العدد يساوي الافتراضي، وده كان بيرجّع عجلة
        # الأدمن للافتراضي بعد أي restart لو عدد القطاعات اتغيّر.
        cleaned = [x for x in data["segments"] if isinstance(x, dict) and x.get("label")]
        if 2 <= len(cleaned) <= 16:
            segments = cleaned
            _segments_migrated = _migrate_segments()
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
    if isinstance(data.get("forced_channels"), list):
        forced_channels.clear()
        forced_channels.extend(data["forced_channels"])
    if isinstance(data.get("channel_gate"), dict):
        channel_gate["enabled"] = bool(data["channel_gate"].get("enabled"))
    try:
        next_channel_id = int(data.get("next_channel_id") or next_channel_id)
    except (TypeError, ValueError):
        pass
    if isinstance(data.get("store_items"), list):
        store_items.clear()
        store_items.extend(data["store_items"])
    if isinstance(data.get("redemptions"), list):
        redemptions.clear()
        redemptions.extend(data["redemptions"])
    if isinstance(data.get("bot"), dict):
        for k in ("secret", "url", "username", "display_name"):
            if isinstance(data["bot"].get(k), str):
                bot_state[k] = data["bot"][k]
        # الأعلام دي كانت بتضيع مع كل restart، فكان البوت بيعيد رفع الصورة
        # وبيحط الاسم تاني في كل تشغيل بارد. بقت بتترجع مع الحالة.
        for k in ("name_set", "photo_set"):
            if k in data["bot"]:
                bot_state[k] = bool(data["bot"][k])
    if isinstance(data.get("invite_seen"), list):
        invite_seen[:] = [str(x) for x in data["invite_seen"]][-2000:]
    if isinstance(data.get("proofs"), list):
        proofs[:] = [x for x in data["proofs"] if isinstance(x, dict)][-1000:]
    try:
        next_proof_id = int(data.get("next_proof_id") or next_proof_id)
    except (TypeError, ValueError):
        pass
    if isinstance(data.get("pending_invites"), list):
        pending_invites[:] = [x for x in data["pending_invites"] if isinstance(x, dict)][-500:]
    if isinstance(data.get("admin_adjust_log"), list):
        admin_adjust_log[:] = [x for x in data["admin_adjust_log"] if isinstance(x, dict)][:300]
    if isinstance(data.get("action_buttons"), list):
        action_buttons[:] = data["action_buttons"]
    if _migrate_cash_wheel():
        _persist("migrate-cash-wheel")
    if _migrate_segment_colors():
        _persist("migrate-segment-colors")
    if _migrate_welcome_v2():
        _persist("migrate-welcome-v2")
    if _migrate_welcome_v3():
        _persist("migrate-welcome-v3")
    if _migrate_rename():
        _persist("migrate-rename")
    try:
        next_action_id = int(data.get("next_action_id") or next_action_id)
    except (TypeError, ValueError):
        pass
    for key, target in (("next_item_id", "next_item_id"), ("next_redemption_id", "next_redemption_id"),
                        ("next_withdrawal_id", "next_withdrawal_id")):
        try:
            if data.get(key):
                globals()[target] = int(data[key])
        except (TypeError, ValueError):
            pass
    return True


def _persist(note: str = "save"):
    """بنحفظ بعد كل تغيير. لو الحفظ فشل، السيرفر بيكمل وبيطبع الخطأ.
    بس لو الحالة نفسها مش محمّلة، ممنوع أي حفظ: ده اللي بيحمي بيانات اللاعبين."""
    if not store.enabled():
        return False
    if _state_error:
        print(f"[store] رفض الحفظ ({note}): الحالة مش محمّلة — {_state_error}", flush=True)
        return False
    try:
        store.save_state(_snapshot(note))
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[store] فشل الحفظ: {exc}", flush=True)
        return False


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
        if _state_error:
            # مفيش نسخة من افتراضيات: الحالة الحقيقية لسه في قاعدة البيانات
            await asyncio.sleep(BACKUP_EVERY)
            continue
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
# لو تحميل الحالة فشل، التطبيق بيقف: بيقرأ خطأ واضح ومابيحفظش أي حاجة،
# عشان مايحصلش إن الافتراضيات تكتب فوق بيانات اللاعبين الحقيقية.
_state_error = None
_last_load_try = 0.0
LOAD_RETRY_SECONDS = 5


def _load_state():
    """بتحمّل الحالة المحفوظة. لو فشلت، بنسجّل الخطأ وبنسيب التطبيق واقف (من غير حفظ)."""
    global _loaded, _state_error, _last_load_try
    _last_load_try = time.time()
    try:
        store.init()
        saved = store.load_state()
        if saved is not None:
            if not _apply(saved):
                raise RuntimeError("الصورة المحفوظة مش سليمة")
            _state_error = None
            print(f"[store] رجعت الحالة المحفوظة ({saved.get('saved_at')})", flush=True)
            print("[welcome] " + str(settings.get("welcome_text") or "").replace("\n", " / "), flush=True)
            print("[wheel] " + str(len(segments)) + " قطاع · الألوان: "
                  + ", ".join(str(x.get("color") or "-") for x in segments), flush=True)
            if _segments_migrated:
                _persist("migrate-double")
                print("[store] ترقية جايزة الدبل لـ 100% بسقف", flush=True)
        _state_error = None
        _loaded = True
    except Exception as exc:  # noqa: BLE001
        _state_error = f"{type(exc).__name__}: {exc}"
        print(f"[store] فشل التحميل — التطبيق واقف ومش بيحفظ: {_state_error}", flush=True)


def _ensure_ready():
    """تتحمّل أول طلب: تحميل الحالة المحفوظة + نسخة احتياطية لو حان وقتها."""
    global _last_check
    if not store.enabled():
        return
    now = time.time()
    if _state_error:
        # بنحاول تاني كل شوية، عشان أي عطل شبكة مؤقت يرجع لوحده
        if now - _last_load_try >= LOAD_RETRY_SECONDS:
            _load_state()
    elif not _loaded:
        _load_state()
    if _state_error:
        return
    _ensure_bot_setup()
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
    """بنضمن إن الحالة محمّلة والنسخة الاحتياطية بتحصل على أي استضافة.
    لو التحميل فشل، بنرد ٥٠٣ على أي طلب بيانات أو حفظ بدل ما نشتغل على افتراضيات.
    القراءة بس من لوحة الإدارة بتفضل شغالة، عشان الأدمن يشوف الخطأ بنفسه."""
    _ensure_ready()
    path = request.url.path
    admin_read = path.startswith("/api/admin/") and request.method == "GET"
    if _state_error and path.startswith("/api/") and not admin_read:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "البيانات مش محمّلة دلوقتي، والتطبيق واقف ومش بيحفظ أي حاجة. جرّب بعد شوية أو كلّم الأدمن.",
                "state_load_failed": True,
            },
        )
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


def current_uid(x_telegram_init_data: str | None = Header(default=None)) -> str:
    """رقم اللاعب من initData الموثّق (أو اللاعب التجريبي في المعاينة)."""
    if not BOT_TOKEN:
        return DEMO_ID
    user = verify_init_data(x_telegram_init_data or "")
    if not user or "id" not in user:
        raise HTTPException(status_code=401, detail="افتح التطبيق من تليجرام")
    return str(user["id"])


def _is_banned(player: dict) -> bool:
    return bool(isinstance(player.get("ban"), dict) and player["ban"].get("reason"))


def _ban_block(player: dict) -> dict:
    """رسالة واحدة للاعب الموقوف: السبب وواضح إنه مش قادر يلف."""
    ban = player.get("ban") or {}
    reason = str(ban.get("reason") or "")
    return {
        "ok": False,
        "banned": True,
        "reason": reason,
        "message": {"title": "حسابك موقوف", "text": f"حسابك موقوف مؤقتاً.\nالسبب: {reason}"},
        "error": f"حسابك موقوف: {reason}",
    }


def _ensure_not_banned(player: dict) -> None:
    """بيمنع أي حركة (لفة، مهمة، شراء، سحب) من لاعب موقوف."""
    if _is_banned(player):
        raise HTTPException(status_code=403, detail=_ban_block(player))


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


def _message(kind: str, prize: str = "", **extra) -> dict:
    """نص الرسالة من الإعدادات، مع تبديل {prize} وأي حقل تاني زي {amount}."""
    m = messages.get(kind, {"title": "", "text": ""})
    text = m["text"].replace("{prize}", prize)
    for key, value in extra.items():
        text = text.replace("{" + key + "}", str(value))
    return {"title": m["title"], "text": text}


def _notify_player(user_id: str, text: str) -> bool:
    """بنبعت رسالة للاعب نفسه على تليجرام (لو عنده رقم مستخدم حقيقي)."""
    if not BOT_TOKEN or not user_id or not str(user_id).lstrip("-").isdigit():
        return False
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data={"chat_id": user_id, "text": text, "disable_web_page_preview": "true"},
            timeout=15,
        )
        if not res.ok:
            print(f"[notify] تليجرام رفض: {res.status_code} {res.text[:160]}", flush=True)
            return False
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[notify] فشل الإرسال: {exc}", flush=True)
        return False


# ---------------------------------------------------------------------------
# 1.d) البوت: الترحيب، الويبهوك، والدعوات الحقيقية
# ---------------------------------------------------------------------------
# كل حاجة البوت بيعرفها محفوظة مع الحالة، فبتفضل بعد أي restart.
bot_state = {"secret": "", "url": "", "username": ""}
invite_seen: list[str] = []       # كل من اتسجلت دعوته مرة واحدة (مفيش عدّ مكرر)
# دعوات مستنية: بتتحسب لما الشخص الجديد يعدّي خطوة الاشتراك، مش أول ما يدخل
pending_invites: list[dict] = []
PENDING_INVITE_DAYS = 7
_bot_setup_done = False


def _bot_api(method: str, payload: dict) -> dict | None:
    """نداء لأي method في Telegram Bot API."""
    if not BOT_TOKEN:
        return None
    try:
        res = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload, timeout=15)
        data = res.json() if res.content else {}
        if not data.get("ok"):
            print(f"[bot] {method} رفض: {str(data)[:200]}", flush=True)
        return data
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] {method} فشل: {exc}", flush=True)
        return None


def _bot_username() -> str:
    return bot_state.get("username") or BOT_USERNAME_FALLBACK


def _referral_link(uid: str) -> str:
    return f"https://t.me/{_bot_username()}?start=inv_{uid}"


def _welcome_keyboard() -> dict:
    """أزرار رسالة الترحيب: التطبيق + طلب السحب بس.

    القنوات مالهاش أي زرار هنا — مكانها شاشة التحقق جوه التطبيق.
    """
    return {"inline_keyboard": [
        [{"text": "🎡 افتح العجلة", "web_app": {"url": APP_URL + "/"}}],
        [{"text": "💸 اطلب سحب", "web_app": {"url": APP_URL + "/?view=wallet"}}],
    ]}


def _send_welcome(chat_id: str) -> bool:
    if not BOT_TOKEN:
        return False
    data = _bot_api("sendMessage", {
        "chat_id": chat_id,
        "text": settings.get("welcome_text") or "",
        "reply_markup": _welcome_keyboard(),
        "disable_web_page_preview": True,
    })
    return bool(data and data.get("ok"))


def _set_bot_photo() -> bool:
    """صورة البوت مرة واحدة من الملف اللي في static، وبعدين بنسيبها في حالها."""
    path = STATIC_DIR / "bot-photo.png"
    if not BOT_TOKEN or not path.exists():
        return False
    data = path.read_bytes()
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/setMyProfilePhoto",
            data={"photo": json.dumps({"type": "static", "photo": "attach://photo_file"})},
            files={"photo_file": ("bot-photo.png", data, "image/png")},
            timeout=40,
        )
        payload = res.json() if res.content else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] setMyProfilePhoto فشل: {exc}", flush=True)
        return False
    if not payload.get("ok"):
        # شكل تاني للطلب لو الأول اترفض
        try:
            res = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/setMyProfilePhoto",
                files={"photo": ("bot-photo.png", data, "image/png")},
                timeout=40,
            )
            payload = res.json() if res.content else {}
        except Exception as exc:  # noqa: BLE001
            print(f"[bot] setMyProfilePhoto فشل (محاولة تانية): {exc}", flush=True)
            return False
    if not payload.get("ok"):
        print(f"[bot] setMyProfilePhoto رفض: {str(payload)[:200]}", flush=True)
        return False
    bot_state["photo_set"] = True
    _persist("bot-photo")
    print("[bot] صورة البوت اتظبطت", flush=True)
    return True


def _ensure_bot_setup():
    """بنسجّل الويبهوك مرة واحدة من جوه التطبيق نفسه (التوكن موجود في البيئة)."""
    global _bot_setup_done
    if _bot_setup_done or not BOT_TOKEN:
        return
    target = f"{APP_URL}/api/telegram/webhook"
    # صورة البوت مرة واحدة: لازم تتجرب قبل الخروج المبكر بتاع الويبهوك،
    # وإلا مش هتتحط أبداً على نسخة الويبهوك بتاعها مسجل بالفعل.
    if not bot_state.get("photo_set"):
        _set_bot_photo()
    if bot_state.get("url") == target and bot_state.get("secret"):
        _bot_setup_done = True
        return
    me = _bot_api("getMe", {})
    if me and me.get("ok"):
        bot_state["username"] = me["result"].get("username") or bot_state.get("username") or ""
    if not bot_state.get("name_set"):
        wanted = str(settings.get("bot_name") or "").strip()
        if wanted:
            named = _bot_api("setMyName", {"name": wanted})
            if named and named.get("ok"):
                bot_state["name_set"] = True
                bot_state["display_name"] = wanted
                print(f"[bot] اسم البوت اتظبط: {wanted}", flush=True)
            else:
                print("[bot] setMyName فشل — هنجرب تاني بعدين", flush=True)
    secret = bot_state.get("secret") or secrets.token_hex(24)
    res = _bot_api("setWebhook", {
        "url": target,
        "secret_token": secret,
        "allowed_updates": ["message"],
    })
    if res and res.get("ok"):
        bot_state.update({"url": target, "secret": secret})
        _persist("bot-webhook")
        print(f"[bot] الويبهوك اتسجل: {target}", flush=True)
    _bot_setup_done = True


def _player_by_id(uid: str, name: str = "لاعب") -> dict:
    if uid not in players:
        players[uid] = new_player(name)
    return players[uid]


def _pending_invite_add(inviter_id: str, joiner_id: str, joiner_name: str = "") -> None:
    """دعوة مستنية: بتتحسب بس لما الشخص يعدّي الاشتراك."""
    pending_invites[:] = [x for x in pending_invites if x.get("joiner") != joiner_id]
    pending_invites.append({"inviter": inviter_id, "joiner": joiner_id,
                            "name": (joiner_name or "").strip()[:40], "at": int(time.time())})
    del pending_invites[:-500]


def _invite_daily_room(player: dict) -> bool:
    """هل اللاعب لسه تحت سقف الدعوات المحسوبة النهاردة؟"""
    cap = max(1, int(settings.get("invite_daily_cap") or 20))
    today = time.strftime("%Y-%m-%d")
    rec = player.get("invite_daily") or {}
    used = int(rec.get("count", 0)) if rec.get("day") == today else 0
    return used < cap


def _invite_daily_bump(player: dict) -> None:
    today = time.strftime("%Y-%m-%d")
    rec = player.get("invite_daily") or {}
    if rec.get("day") != today:
        rec = {"day": today, "count": 0}
    rec["count"] = int(rec.get("count", 0)) + 1
    player["invite_daily"] = rec


INVITE_LOG_MAX = 50


def _invite_log_add(inviter: dict, name: str, state: str, at: int | None = None) -> None:
    """بنحفظ آخر الدعوات عشان تظهر في «حسابي»: اللي خلصت واللي لسه مستنية."""
    log = inviter.get("invite_log")
    if not isinstance(log, list):
        log = []
    log.insert(0, {"name": (name or "صاحبك").strip()[:40], "state": state,
                   "at": int(at or time.time())})
    inviter["invite_log"] = log[:INVITE_LOG_MAX]


def _invite_history(player: dict, uid: str) -> list[dict]:
    """الدعوات المكتملة + المستنية لصاحب اللينك، الأحدث الأول."""
    done = [dict(x, state="done") for x in (player.get("invite_log") or []) if isinstance(x, dict)]
    pending = [{"name": x.get("name") or "صاحبك", "state": "pending", "at": int(x.get("at") or 0)}
               for x in pending_invites if str(x.get("inviter")) == str(uid)]
    rows = done + pending
    rows.sort(key=lambda r: int(r.get("at") or 0), reverse=True)
    return rows[:30]


def _invite_credit(inviter: dict, need: int, note: str = "موثّقة") -> bool:
    """بتزوّد عدّاد الدعوات، ولما يكمّل العتبة: لفة زيادة + علامة احتفال،
    والعداد يرجع صفر. العلامة بتفضل لحد ما اللاعب يشوف الاحتفال بنفسه."""
    inviter["invites"] = int(inviter.get("invites", 0)) + 1
    if inviter["invites"] < need:
        return False
    inviter["spins_left"] = int(inviter.get("spins_left", 0)) + 1
    inviter["invites"] = 0
    inviter["invite_win"] = {"need": need, "at": int(time.time()),
                             "spins": int(inviter["spins_left"])}
    _log(inviter, "spin", f"كمّلت {need} دعوات {note} — خدت لفة زيادة", 0)
    return True


def _count_pending_invite(joiner_id: str, joiner_name: str = "") -> dict | None:
    """بتتنادى لما شخص يعدّي خطوة الاشتراك: بتسجل الدعوة لصاحب اللينك."""
    now = int(time.time())
    item = next((x for x in reversed(pending_invites) if x.get("joiner") == joiner_id), None)
    if not item:
        return None
    pending_invites.remove(item)
    if now - int(item.get("at") or 0) > PENDING_INVITE_DAYS * 86400:
        print("[invite] دعوة قديمة أكتر من ٧ أيام — اتشالت", flush=True)
        _persist("invite-expired")
        return None
    inviter_id = str(item.get("inviter") or "")
    if not inviter_id.isdigit() or inviter_id == joiner_id:
        return None
    inviter = _player_by_id(inviter_id)
    if not _invite_daily_room(inviter):
        print(f"[invite] سقف اليوم اتملى للاعب {inviter_id}", flush=True)
        _persist("invite-capped")
        return {"counted": False, "capped": True}
    need = max(1, int(settings.get("invites_per_spin") or 3))
    _invite_daily_bump(inviter)
    _invite_log_add(inviter, joiner_name or str(item.get("name") or ""), "done", now)
    got_spin = _invite_credit(inviter, need)
    left = need - int(inviter.get("invites", 0))
    _persist("invite-counted")
    name = joiner_name or "صاحبك"
    if got_spin:
        text = _message("invite_join_spin", name=name, n=left)["text"]
    else:
        text = _message("invite_join", name=name, n=left)["text"]
    _notify_player(inviter_id, text)
    return {"invites": inviter["invites"], "left": left, "got_spin": got_spin}


def _register_invite(inviter_id: str, joiner_id: str, joiner_name: str) -> dict:
    """تسجيل دعوة حقيقية: نفس العداد ونفس العتبة اللي العجلة بتقراهم."""
    inviter = _player_by_id(inviter_id)
    need = max(1, int(settings.get("invites_per_spin") or 3))
    got_spin = _invite_credit(inviter, need, "موثّقة")
    left = need - int(inviter.get("invites", 0))
    _persist("invite-join")
    return {"invites": inviter["invites"], "need": need, "left": left, "got_spin": got_spin}


def _handle_update(update: dict) -> None:
    """بيرد على /start، وبيستقبل صور إثبات المهام، وبيتعامل مع أزرارها."""
    cb = update.get("callback_query") or {}
    if cb:
        _handle_callback(cb)
        return
    msg = update.get("message") or {}
    photo = msg.get("photo") or []
    if photo:
        _handle_photo(msg, photo)
        return
    text = (msg.get("text") or "").strip()
    chat = msg.get("chat") or {}
    frm = msg.get("from") or {}
    chat_id = chat.get("id")
    uid = str(frm.get("id") or "")
    if not chat_id or not uid:
        return
    _maybe = players.get(uid)
    if _maybe is not None and _is_banned(_maybe):
        _bot_api("sendMessage", {"chat_id": chat_id, "text": _ban_block(_maybe)["message"]["text"]})
        return
    name = frm.get("first_name") or frm.get("username") or "صاحبك"
    if not text.startswith("/start"):
        return
    parts = text.split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    _send_welcome(str(chat_id))
    if payload.startswith("inv_"):
        inviter_id = payload[4:]
        if inviter_id.isdigit() and inviter_id != uid and uid not in invite_seen:
            invite_seen.append(uid)
            del invite_seen[:-2000]
            # مش بنحسبها دلوقتي: بتتحسب لما يعدّي خطوة الاشتراك
            _pending_invite_add(inviter_id, uid, frm.get("first_name") or frm.get("username") or "")


def _handle_photo(msg: dict, photo: list) -> None:
    """اللاعب بعت صورة: بنسأله تبعتها لأني مهمة."""
    frm = msg.get("from") or {}
    chat = msg.get("chat") or {}
    uid = str(frm.get("id") or "")
    chat_id = chat.get("id")
    if not uid or not chat_id:
        return
    file_id = photo[-1].get("file_id") if photo else ""
    if not file_id:
        return
    player = _player_by_id(uid, frm.get("first_name") or "لاعب")
    open_tasks = _player_proof_tasks(player)
    if not open_tasks:
        _bot_api("sendMessage", {
            "chat_id": chat_id,
            "text": "مفيش مهمة محتاجة صورة دلوقتي. لو خلصت مهمة قبل كده، استنى المراجعة.",
        })
        return
    proof_pending[uid] = file_id
    rows = [[{"text": t["title"], "callback_data": f"proof:{t['id']}"}] for t in open_tasks]
    _bot_api("sendMessage", {
        "chat_id": chat_id,
        "text": "استلمت الصورة ✅ — تبعتها لأني مهمة؟",
        "reply_markup": {"inline_keyboard": rows},
    })


def _handle_callback(cb: dict) -> None:
    """زرار اختيار المهمة اللي الصورة بتبعتها."""
    data = cb.get("data") or ""
    frm = cb.get("from") or {}
    uid = str(frm.get("id") or "")
    cb_id = cb.get("id") or ""
    if not data.startswith("proof:") or not uid:
        return
    task_id = data.split(":", 1)[1]
    file_id = proof_pending.get(uid) or ""
    if not task_id.isdigit() or not file_id:
        _bot_api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "الصورة خلصت، ابعت واحدة تانية."})
        return
    ok = _proof_submit(uid, frm.get("first_name") or "", int(task_id), file_id)
    proof_pending.pop(uid, None)
    task = next((t for t in tasks if t["id"] == int(task_id)), None)
    title = task.get("title") if task else "المهمة"
    _bot_api("answerCallbackQuery", {"callback_query_id": cb_id, "text": "تم ✅" if ok else "مش متاح"})
    _bot_api("sendMessage", {
        "chat_id": frm.get("id"),
        "text": (f"وصلت صورة «{title}» ✅ — المكافأة بتتصرف بعد المراجعة، وهنبلغك هنا."
                 if ok else "مش قادر أسجل الصورة دي على المهمة. جرّب مهمة تانية أو ابعت الصورة تاني."),
    })


def _channel_rows(uid: str, fresh: bool = False) -> list[dict]:
    """صف لكل قناة: الاسم واليوزر ولينك الاشتراك، وهل هو مشترك فعلًا.

    نفس دالة الفحص اللي بوابة اللف بتستخدمها (getChatMember)، مفيش نسخة تانية.
    """
    rows = []
    player = players.get(uid) or {}
    open_done = bool(player.get("open_channels_done"))
    for ch in forced_channels:
        kind = _channel_kind(ch)
        if kind == "open" and open_done:
            # القناة غير الإجبارية بتتعرض أول مرة بس، وبعد كده مش بتسأل تاني
            continue
        chat = ch["chat"]
        link = _channel_link(chat)
        username = chat if chat.startswith("@") else ""
        joined = False
        why = ""
        if kind == "verified" and BOT_TOKEN and uid.isdigit():
            key = f"{uid}|{chat}"
            if fresh:
                _CHANNEL_CACHE.pop(key, None)
            status, why_txt = _tg_get_chat_member(chat, uid)
            joined = status == "member"
            if status == "member":
                _CHANNEL_CACHE[key] = time.time() + CHANNEL_CACHE_SECONDS
            if status == "config_error":
                why = why_txt
        elif kind == "open":
            # القناة المفتوحة مش بتتحقق، ومالهاش لزوم تعطّل حد
            joined = True
        rows.append({
            "id": ch["id"],
            "title": ch.get("title") or chat,
            "chat": chat,
            "username": username,
            "link": link,
            "kind": kind,
            "mandatory": kind == "verified",
            "joined": joined,
            "error": why,
        })
    return rows


def _gate_state(uid: str, fresh: bool = False) -> dict:
    player = players.get(uid) or {}
    rows = _channel_rows(uid, fresh=fresh)
    # في المعاينة المحلية (من غير توكن) مفيش تحقق ممكن، فالبوابة مش بتعطّل حد
    enabled = bool(channel_gate.get("enabled") and forced_channels and BOT_TOKEN)
    blocking = [r for r in rows if r["mandatory"] and not r["joined"]]
    broken = [r for r in rows if r.get("error")]
    passed = (not enabled) or (not blocking)
    if enabled and passed and rows and not player.get("open_channels_done"):
        player["open_channels_done"] = True
        _persist("open-channels-done")
    return {
        "enabled": enabled,
        "pass": passed,
        "channels": rows,
        "blocking": [r["id"] for r in blocking],
        "broken": [{"title": r["title"], "error": r["error"]} for r in broken],
    }


@app.get("/api/gate")
def gate_state(uid: str = Depends(current_uid)):
    return _gate_state(uid)


class GateVerify(BaseModel):
    name: str = ""


@app.post("/api/gate/verify")
def gate_verify(body: GateVerify, uid: str = Depends(current_uid)):
    """التحقق الحقيقي: بنسأل تليجرام عن كل قناة، وبعدها بنحسب الدعوة لو عدّى."""
    state_now = _gate_state(uid, fresh=True)
    counted = None
    if state_now["pass"]:
        counted = _count_pending_invite(uid, body.name)
    return {**state_now, "counted": counted}


def _channel_ref(chat: str) -> str:
    """تنضيف اسم القناة: @username أو رقم زي -100123، أو لينك t.me."""
    chat = (chat or "").strip()
    if not chat:
        return ""
    for prefix in ("https://", "http://"):
        if chat.startswith(prefix):
            chat = chat[len(prefix):]
    if chat.startswith("t.me/"):
        chat = chat[5:]
    chat = chat.strip().strip("/")
    if chat.startswith("@"):
        return chat
    if chat.lstrip("-").isdigit():
        return chat
    return "@" + chat


def _tg_get_chat_member(chat: str, user_id: str) -> tuple[str, str]:
    """بنسأل تليجرام: اللاعب ده مشترك في القناة؟

    بيرجّع (الحالة، السبب)، والحالة واحدة من: member / not_member / config_error.
    config_error معناها إن السؤال نفسه مش نافع (البوت مش أدمن مثلاً)، ودي مش
    نفس معنى "مش مشترك".
    """
    if not BOT_TOKEN:
        return "config_error", "توكن البوت مش متظبّط"
    try:
        res = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getChatMember",
            data={"chat_id": chat, "user_id": user_id},
            timeout=15,
        )
        data = res.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[channels] فشل الاتصال بتليجرام: {exc}", flush=True)
        return "config_error", "مش قادر أسأل تليجرام دلوقتي"

    if not data.get("ok"):
        desc = (data.get("description") or "").lower()
        print(f"[channels] getChatMember رفض: {desc[:200]}", flush=True)
        if any(k in desc for k in ("not enough rights", "member list is inaccessible",
                                   "chat not found", "bot is not a member", "not a member")):
            return "config_error", "البوت مش أدمن في القناة دي"
        return "config_error", "مش قادر أتأكد من الاشتراك"

    result = data.get("result") or {}
    status = result.get("status", "")
    if status in ("creator", "administrator", "member"):
        return "member", ""
    if status == "restricted":
        return ("member" if result.get("is_member") is True else "not_member"), ""
    return "not_member", ""


def _uid_from_init_data(init_data: str | None) -> str:
    """رقم المستخدم من initData موثّق، أو اللاعب التجريبي في وضع المعاينة."""
    if not BOT_TOKEN:
        return DEMO_ID
    user = verify_init_data(init_data or "")
    return str(user["id"]) if user and "id" in user else ""


def _channel_kind(ch: dict) -> str:
    return "open" if (ch.get("kind") or "verified") == "open" else "verified"


def _channel_link(chat: str) -> str:
    """لينك الاشتراك اللي بيظهر للاعب."""
    chat = (chat or "").strip()
    if chat.startswith("@"):
        return f"https://t.me/{chat[1:]}"
    return ""


def _check_channel_gate(user_id: str) -> dict | None:
    """لو شرط الاشتراك شغال واللاعب مش مشترك، بيرجّع رسالة رفض واضحة.

    القنوات المفتوحة (kind=open) مش بتتحقق خالص — بتتعرض بس كلينكات اشتراك.
    """
    if not channel_gate.get("enabled") or not forced_channels:
        return None

    verified = [c for c in forced_channels if _channel_kind(c) == "verified"]
    if not verified:
        return None
    if not BOT_TOKEN:
        return None  # وضع المعاينة: مفيش تحقق ممكن

    missing = []
    for ch in verified:
        key = f"{user_id}|{ch['chat']}"
        if _CHANNEL_CACHE.get(key, 0) > time.time():
            continue
        status, why = _tg_get_chat_member(ch["chat"], user_id)
        if status == "member":
            _CHANNEL_CACHE[key] = time.time() + CHANNEL_CACHE_SECONDS
            continue
        if status == "config_error":
            name = ch.get("title") or ch["chat"]
            return {
                "ok": False,
                "need_setup": True,
                "message": {
                    "title": "مشكلة في الإعدادات",
                    "text": f"مش قادر أتأكد من الاشتراك في «{name}». {why}. كلّم الأدمن.",
                },
            }
        missing.append(ch)

    if not missing:
        return None

    names = " و ".join(f"«{c.get('title') or c['chat']}»" for c in missing)
    return {
        "ok": False,
        "need_join": [c["chat"] for c in missing],
        "need_join_links": [_channel_link(c["chat"]) for c in missing],
        "message": {
            "title": "اشترك الأول",
            "text": f"لازم تشترك في {names} الأول، وبعدها ارجع العب.",
        },
    }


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
def get_state(state=Depends(current_player), uid: str = Depends(current_uid)):
    state.setdefault("total_earned", state["balance"])
    state.setdefault("withdrawals", [])
    state.setdefault("redemptions", [])
    if _is_banned(state):
        return {"banned": True, "reason": str((state.get("ban") or {}).get("reason") or ""),
                "name": state.get("name") or ""}
    return {
        **state,
        "segments": [s["label"] for s in segments],
        "segment_kinds": [s["kind"] for s in segments],
        "segment_colors": [s.get("color") or "" for s in segments],
        "tasks": [_player_task(t, state) for t in tasks],
        "invites_per_spin": settings["invites_per_spin"],
        "invite_win": state.get("invite_win") or None,
        "invite_history": _invite_history(state, uid),
        "min_withdraw": settings["min_withdraw"],
        "messages": messages,
        "channels": _player_channels(),
        "gate": _gate_state(uid),
        "store_count": len([i for i in store_items if i.get("visible", True)]),
        "sound_tap": bool(settings.get("sound_tap", True)),
        "sound_spin": bool(settings.get("sound_spin", True)),
        "invite_link": _referral_link(uid),
        "action_buttons": _player_action_buttons(state, uid) if settings.get("action_buttons_live") else [],
    }


@app.post("/api/invite/seen")
def invite_win_seen(state=Depends(current_player)):
    """اللاعب شاف لحظة «مبروك كسبت لفة» — بعد كده بنشيل العلامة (العداد أصلاً صفر)."""
    if state.pop("invite_win", None) is not None:
        _persist("invite-seen")
    return {"ok": True, "invites": int(state.get("invites", 0))}


@app.post("/api/spin")
def spin(state=Depends(current_player), x_telegram_init_data: str | None = Header(default=None)):
    _ensure_not_banned(state)
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked
    if state["spins_left"] <= 0:
        return {"ok": False, "message": _message("no_spins"), "error": _message("no_spins")["text"]}

    index = _pick_segment()
    seg = segments[index]
    state["spins_left"] -= 1

    if seg["kind"] == "cash":
        state["balance"] += seg["value"]
        state["total_earned"] = round(state.get("total_earned", 0) + seg["value"], 2)
        _log(state, "win", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "points":
        state["points"] += seg["value"]
        _log(state, "points", f"كسبت {seg['label']}", seg["value"])
    elif seg["kind"] == "spin":
        extra = max(1, int(seg.get("value") or 1))
        state["spins_left"] += extra
        _log(state, "spin", f"{seg['label']} +{extra} لفة", 0)
    elif seg["kind"] == "double":
        # زيادة بنسبة الجايزة (100% = دبل) بس بسقف من الإعدادات عشان الاقتصاد مايتفجّرش
        bonus = max(10, int(state["points"] * seg["value"] / 100))
        bonus = min(bonus, int(settings.get("double_max_bonus") or 100))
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
def do_task(task_id: int, state=Depends(current_player), uid: str = Depends(current_uid),
            x_telegram_init_data: str | None = Header(default=None)):
    """إنهاء مهمة. مهام الاشتراك بتتحقق من تليجرام، ومهام الإثبات بتروح للمراجعة."""
    _ensure_not_banned(state)
    task = next((t for t in tasks if t["id"] == task_id), None)
    if not task:
        return {"ok": False, "error": "مهمة غير معروفة"}
    rec = _task_rec(state, task_id)
    if rec.get("status") == "done":
        return {"ok": False, "error": "المهمة دي خلصت خلاص"}
    kind = task.get("type") or "subscribe"

    if kind == "subscribe":
        channel = (task.get("channel") or "").strip()
        if not channel:
            return {"ok": False, "error": "المهمة دي مش متظبطة: مفيش قناة محددة. كلّم الأدمن."}
        who = _uid_from_init_data(x_telegram_init_data) or uid
        if not BOT_TOKEN:
            return {"ok": False, "error": "التحقق مش متاح في المعاينة"}
        status, why = _tg_get_chat_member(channel, who)
        if status == "config_error":
            return {
                "ok": False,
                "need_setup": True,
                "error": f"مش قادر أتأكد من الاشتراك في «{task.get('title')}». {why}. كلّم الأدمن.",
            }
        if status != "member":
            return {"ok": False, "error": "لسه مش مشترك في القناة. اشترك الأول وبعدها دوس تحقق."}

    if kind == "proof":
        return {"ok": False, "error": "المهمة دي بتتحقق بصورة: ابعت الصورة للبوت وهو هيقولك تبعتها لأني مهمة."}

    if rec.get("status") == "pending_review":
        return {"ok": False, "error": "إثباتك تحت المراجعة، استنى الموافقة."}

    _task_reward(state, task)
    rec.update({"status": "done", "at": time.strftime("%Y-%m-%d %H:%M")})
    task["done"] = True
    _persist("task")
    return {"ok": True, "balance": state["balance"], "points": state["points"],
            "spins_left": state["spins_left"], "task_state": rec}


# ---------------------------------------------------------------------------
# 2.c) مهام الإثبات بالصورة (البوت بيستقبل الصورة، والأدمن بيراجعها)
# ---------------------------------------------------------------------------
proofs: list[dict] = []          # {id, task_id, user_id, user_name, file_id, at, status, reason, attempts}
next_proof_id = 1
proof_pending: dict = {}         # user_id -> file_id لحد ما يختار المهمة


def _player_proof_tasks(player: dict) -> list[dict]:
    """المهام اللي اللاعب لسه يقدر يبعت لها صورة."""
    out = []
    for t in tasks:
        if (t.get("type") or "") != "proof":
            continue
        rec = _task_rec(player, t["id"])
        if rec.get("status") == "done":
            continue
        if rec.get("status") == "locked":
            continue
        if rec.get("status") == "pending_review":
            continue
        out.append(t)
    return out


def _proof_submit(user_id: str, user_name: str, task_id: int, file_id: str) -> bool:
    global next_proof_id
    player = _player_by_id(user_id, user_name or "لاعب")
    task = next((t for t in tasks if t["id"] == task_id and (t.get("type") or "") == "proof"), None)
    if not task:
        return False
    rec = _task_rec(player, task_id)
    if rec.get("status") in ("done", "locked", "pending_review"):
        return False
    rec["attempts"] = int(rec.get("attempts", 0)) + 1
    rec["status"] = "pending_review"
    rec["at"] = time.strftime("%Y-%m-%d %H:%M")
    proofs.append({
        "id": next_proof_id,
        "task_id": task_id,
        "task_title": task.get("title") or "",
        "user_id": user_id,
        "user_name": player.get("name") or user_name,
        "file_id": file_id,
        "at": rec["at"],
        "status": "pending",
        "reason": "",
        "attempts": rec["attempts"],
    })
    next_proof_id += 1
    _persist("proof-submit")
    return True


class ProofDecision(BaseModel):
    action: Literal["approve", "reject"] = "approve"
    reason: str = ""


@app.post("/api/admin/proofs/{pid}/decision")
def admin_proof_decision(pid: int, body: ProofDecision, user=Depends(admin_user)):
    """قرار الأدمن على إثبات صورة: موافقة بتصرف المكافأة، ورفض بيرجّع السبب للاعب."""
    proof = next((x for x in proofs if x["id"] == pid), None)
    if not proof:
        return {"ok": False, "error": "الإثبات مش موجود"}
    if proof.get("status") != "pending":
        return {"ok": False, "error": "الإثبات ده اتقرر خلاص"}
    player = _player_by_id(proof["user_id"], proof.get("user_name") or "لاعب")
    rec = _task_rec(player, proof["task_id"])
    task = next((t for t in tasks if t["id"] == proof["task_id"]), None)
    if body.action == "approve":
        _task_reward(player, task or {"title": proof.get("task_title") or "مهمة", "reward_kind": "points", "reward_value": 0})
        rec.update({"status": "done", "at": time.strftime("%Y-%m-%d %H:%M")})
        proof["status"] = "approved"
        _notify_player(proof["user_id"], f"تم قبول إثبات «{proof.get('task_title')}» ✅ — المكافأة وصلت.")
    else:
        reason = (body.reason or "").strip()
        if not reason:
            return {"ok": False, "error": "اكتب سبب الرفض الأول"}
        proof["status"] = "rejected"
        proof["reason"] = reason
        attempts = int(rec.get("attempts", 0))
        rec["status"] = "locked" if attempts >= PROOF_MAX_ATTEMPTS else "rejected"
        rec["reason"] = reason
        left = max(0, PROOF_MAX_ATTEMPTS - attempts)
        tail = "مش هينفع تبعت تاني — كلّم الأدمن." if left == 0 else f"فاضلك {left} محاولة واحدة، ابعت صورة أوضح."
        _notify_player(proof["user_id"], f"إثبات «{proof.get('task_title')}» اترفض.\nالسبب: {reason}\n{tail}")
    _persist("proof-decision")
    return {"ok": True, "proof": proof}


@app.post("/api/admin/proofs/{pid}/reopen")
def admin_proof_reopen(pid: int, user=Depends(admin_user)):
    """فتح محاولة جديدة للاعب بعد ما اتقفل."""
    proof = next((x for x in proofs if x["id"] == pid), None)
    if not proof:
        return {"ok": False, "error": "الإثبات مش موجود"}
    player = _player_by_id(proof["user_id"], proof.get("user_name") or "لاعب")
    rec = _task_rec(player, proof["task_id"])
    rec.update({"status": "open", "attempts": 0, "reason": ""})
    proof["status"] = "reopened"
    _persist("proof-reopen")
    _notify_player(proof["user_id"], f"الأدمن فتح لك محاولة جديدة في «{proof.get('task_title')}». ابعت الصورة تاني.")
    return {"ok": True, "proof": proof}


@app.get("/api/proof/image/{pid}")
def proof_image(pid: int):
    """صورة الإثبات بتتجاب من تليجرام بالتوكن، مش متخزنة عندنا."""
    proof = next((p for p in proofs if p["id"] == pid), None)
    if not proof or not BOT_TOKEN:
        raise HTTPException(status_code=404, detail="مش موجود")
    info = _bot_api("getFile", {"file_id": proof["file_id"]})
    path = ((info or {}).get("result") or {}).get("file_path")
    if not path:
        raise HTTPException(status_code=404, detail="الصورة مش متاحة")
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{path}"
    try:
        res = requests.get(url, timeout=20)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="تعذر تحميل الصورة")
    if not res.ok:
        raise HTTPException(status_code=502, detail="تعذر تحميل الصورة")
    return Response(content=res.content, media_type=res.headers.get("content-type") or "image/jpeg")


@app.get("/api/invite/link")
def invite_link(uid: str = Depends(current_uid)):
    """لينك الدعوة الحقيقي. الدعوة بتتحسب لما حد يدخل من اللينك، مش لما تدوس إنت."""
    need = max(1, int(settings.get("invites_per_spin") or 3))
    player = _player_by_id(uid)
    invites = int(player.get("invites", 0))
    return {
        "ok": True,
        "link": _referral_link(uid),
        "invites": invites,
        "need": need,
        "left": need - (invites % need),
        "bot": _bot_username(),
    }


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request):
    """تيليجرام بيبعت هنا أي رسالة للبوت (بس بالسر اللي إحنا حاطينه)."""
    expected = bot_state.get("secret") or ""
    got = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not expected or not hmac.compare_digest(got, expected):
        raise HTTPException(status_code=403, detail="no")
    try:
        update = await request.json()
    except Exception:  # noqa: BLE001
        return {"ok": True}
    try:
        _handle_update(update)
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] فشل معالجة تحديث: {exc}", flush=True)
    return {"ok": True}


def _player_channels() -> list[dict]:
    """القنوات اللي بتتعرض للاعب في التطبيق."""
    if not channel_gate.get("enabled"):
        return []
    return [
        {
            "id": c["id"],
            "title": c.get("title") or c["chat"],
            "chat": c["chat"],
            "kind": _channel_kind(c),
            "link": _channel_link(c["chat"]),
        }
        for c in forced_channels
    ]


class Withdraw(BaseModel):
    amount: float
    method: str = "فودافون كاش"
    phone: str = ""


@app.post("/api/withdraw")
def withdraw(req: Withdraw, state=Depends(current_player),
             x_telegram_init_data: str | None = Header(default=None)):
    """طلب سحب: المبلغ بيتحجز من الرصيد، والأدمن هو اللي بيوافق ويدفع بره التطبيق.

    مفيش أي تحويل أوتوماتيك ومفيش أي بوابة دفع — السيرفر بيسجل الطلب والقرار بس.
    """
    _ensure_not_banned(state)
    global next_withdrawal_id
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked
    if req.amount < settings["min_withdraw"]:
        return {"ok": False, "error": f"أقل مبلغ للسحب {settings['min_withdraw']} جنيه"}
    if req.amount > state["balance"]:
        return {"ok": False, "error": "المبلغ أكبر من رصيدك"}

    state.setdefault("withdrawals", [])
    state["balance"] = round(state["balance"] - req.amount, 2)
    rec = {
        "id": next_withdrawal_id,
        "amount": round(req.amount, 2),
        "method": req.method,
        "phone": (req.phone or "").strip(),
        "status": "pending",
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "decided_at": "",
    }
    next_withdrawal_id += 1
    state["withdrawals"].insert(0, rec)
    _log(state, "withdraw", f"طلب سحب {req.amount:g} جنيه — {req.method}", -req.amount)
    _persist("withdraw-request")
    return {
        "ok": True,
        "message": f"اتسجل طلب سحب {req.amount:g} جنيه على {req.method}. هيتوافق عليه ويتدفع، وهيوصلك إشعار على تليجرام.",
        "balance": state["balance"],
        "request": rec,
    }


# ---------------------------------------------------------------------------
# 2.b) المتجر: استبدال النقاط
# ---------------------------------------------------------------------------
def _stock_left(item: dict) -> int:
    """المخزون المتاح: لعنصر كود = الأكواد اللي متستخدمتش، ولليدوي = stock."""
    if item.get("kind") == "code":
        return len([c for c in item.get("codes", []) if not c.get("used_by")])
    stock = int(item.get("stock", -1))
    return stock if stock >= 0 else 999999


# صور المتجر بتتخزن في سطر لوحدها في قاعدة البيانات (مش جوه حالة اللعبة)،
# وبتتقدم من endpoint لوحده مع كاش طويل عشان الحالة تفضل صغيرة على الموبايل.
_image_memory: dict[int, tuple[str, str]] = {}


def _split_data_url(data_url: str) -> tuple[str, str]:
    """data:image/jpeg;base64,.... → (الميم تايب، البيس64)."""
    data_url = (data_url or "").strip()
    if not data_url.startswith("data:") or "," not in data_url:
        return "", ""
    head, b64 = data_url.split(",", 1)
    mime = head[5:].split(";")[0] or "image/jpeg"
    if not mime.startswith("image/"):
        return "", ""
    return mime, b64


def _save_item_image(item_id: int, data_url: str) -> str:
    """بنحفظ الصورة ونرجّع رقم إصدار قصير (للكاش بستينج)."""
    mime, b64 = _split_data_url(data_url)
    if not b64:
        return ""
    version = hashlib.sha256(b64.encode()).hexdigest()[:8]
    if store.enabled():
        try:
            store.save_item_image(item_id, mime, b64)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل حفظ الصورة: {exc}", flush=True)
            _image_memory[item_id] = (mime, b64)
    else:
        _image_memory[item_id] = (mime, b64)
    return version


def _drop_item_image(item_id: int):
    _image_memory.pop(item_id, None)
    if store.enabled():
        try:
            store.delete_item_image(item_id)
        except Exception as exc:  # noqa: BLE001
            print(f"[store] فشل مسح الصورة: {exc}", flush=True)


@app.get("/api/store/image/{item_id}")
def store_image(item_id: int):
    """صورة عنصر المتجر. كاش طويل لأن اللينك فيه رقم الإصدار."""
    got = None
    if store.enabled():
        try:
            got = store.get_item_image(item_id)
        except Exception:  # noqa: BLE001
            got = None
    if not got:
        got = _image_memory.get(item_id)
    if not got:
        raise HTTPException(status_code=404, detail="مفيش صورة")
    mime, b64 = got
    try:
        raw = base64.b64decode(b64)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="الصورة مش سليمة")
    return Response(
        content=raw,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


def _item_public(item: dict) -> dict:
    image = ""
    if item.get("has_image"):
        image = f"/api/store/image/{item['id']}?v={item.get('image_version', '1')}"
    return {
        "id": item["id"],
        "title": item["title"],
        "desc": item.get("desc", ""),
        "image": image,
        "price": int(item.get("price", 0)),
        "kind": item.get("kind", "manual"),
        "stock_left": _stock_left(item),
    }


@app.get("/api/store")
def get_store(state=Depends(current_player)):
    state.setdefault("redemptions", [])
    return {
        "items": [_item_public(i) for i in store_items if i.get("visible", True)],
        "points": state["points"],
        "redemptions": state["redemptions"][:10],
    }


class RedeemIn(BaseModel):
    item_id: int


@app.post("/api/store/redeem")
def redeem(body: RedeemIn, state=Depends(current_player),
           x_telegram_init_data: str | None = Header(default=None)):
    """استبدال نقاط: النقاط بتتحجز على طول.

    - عنصر كود: أول كود متستخدمش بيتبعت للاعب على تليجرام على طول.
    - عنصر يدوي: الطلب بيفضل مستني موافقة الأدمن (رفض = رجوع النقاط).
    """
    global next_redemption_id
    _ensure_not_banned(state)
    blocked = _check_channel_gate(_uid_from_init_data(x_telegram_init_data))
    if blocked:
        return blocked

    item = next((i for i in store_items if i["id"] == body.item_id), None)
    if not item or not item.get("visible", True):
        return {"ok": False, "error": "العنصر ده مش موجود"}

    uid = _uid_from_init_data(x_telegram_init_data) or DEMO_ID
    price = int(item.get("price", 0))
    if state["points"] < price:
        return {"ok": False, "error": "نقاطك مش كفاية للاستبدال ده"}
    if _stock_left(item) <= 0:
        return {"ok": False, "message": _message("store_out", item=item["title"]),
                "error": "خلص من المخزن"}

    state.setdefault("redemptions", [])
    state["points"] -= price

    rec = {
        "id": next_redemption_id,
        "item_id": item["id"],
        "item_title": item["title"],
        "user_id": uid,
        "user_name": state.get("name", ""),
        "points": price,
        "status": "pending",
        "code": "",
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "decided_at": "",
    }
    next_redemption_id += 1

    message = None
    if item.get("kind") == "code":
        for c in item.get("codes", []):
            if not c.get("used_by"):
                c["used_by"] = uid
                c["used_at"] = rec["at"]
                c["redemption_id"] = rec["id"]
                rec["code"] = c["code"]
                break
        rec["status"] = "delivered"
        rec["decided_at"] = rec["at"]
        message = _message("store_code", item=item["title"], code=rec["code"])
        _notify_player(uid, f"{message['title']}\n{message['text']}")
    else:
        if int(item.get("stock", -1)) > 0:
            item["stock"] = int(item["stock"]) - 1
        message = _message("store_pending", item=item["title"], N=price)
        _notify_player(uid, f"{message['title']}\n{message['text']}")

    state["redemptions"].insert(0, rec)
    _log(state, "store", f"استبدال «{item['title']}» بـ {price} نقطة", -price)
    _persist("store-redeem")
    return {
        "ok": True,
        "message": message,
        "points": state["points"],
        "request": rec,
        "code": rec["code"],
        "stock_left": _stock_left(item),
    }


# ---------------------------------------------------------------------------
# 3) لوحة الإدارة
# ---------------------------------------------------------------------------
admin_adjust_log: list[dict] = []


class AdjustIn(BaseModel):
    money: float = 0.0
    points: float = 0.0
    note: str = ""


@app.post("/api/admin/players/{pid}/adjust")
def admin_adjust_player(pid: str, body: AdjustIn, user=Depends(admin_user)):
    """الأدمن بيزوّد أو بيخصم فلوس ونقاط لأي لاعب، والتغيير بيتسجل باسمه."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    money = round(float(body.money or 0), 2)
    points = float(body.points or 0)
    if money == 0 and points == 0:
        return {"ok": False, "error": "اكتب مبلغ أو نقاط (بالسالب للخصم)"}
    before = {"balance": float(player.get("balance", 0)), "points": float(player.get("points", 0))}
    new_balance = round(before["balance"] + money, 2)
    new_points = before["points"] + points
    if new_balance < 0:
        return {"ok": False, "error": f"الرصيد مش هيكفي: معاه {before['balance']:.2f} جنيه"}
    if new_points < 0:
        return {"ok": False, "error": f"النقاط مش هتكفي: معاه {before['points']:.0f} نقطة"}
    player["balance"] = new_balance
    player["points"] = new_points
    if money > 0:
        player["total_earned"] = round(float(player.get("total_earned", 0)) + money, 2)
    entry = {
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "admin": str(user.get("id", "")),
        "admin_name": user.get("first_name") or user.get("username") or "",
        "player": pid,
        "player_name": player.get("name") or "",
        "money": money,
        "points": points,
        "before_balance": before["balance"],
        "before_points": before["points"],
        "after_balance": new_balance,
        "after_points": new_points,
        "note": (body.note or "").strip()[:120],
    }
    admin_adjust_log.insert(0, entry)
    del admin_adjust_log[300:]
    _persist("admin-adjust")
    return {"ok": True, "entry": entry,
            "player": {"id": pid, "name": player.get("name"), "balance": new_balance, "points": new_points}}


class BanIn(BaseModel):
    reason: str = ""


@app.post("/api/admin/players/{pid}/ban")
def admin_ban_player(pid: str, body: BanIn, user=Depends(admin_user)):
    """إيقاف لاعب بسبب مكتوب. السبب إجباري وبيتسجل في سجل التعديلات."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    reason = (body.reason or "").strip()
    if not reason:
        return {"ok": False, "error": "لازم تكتب سبب الإيقاف"}
    if _is_banned(player):
        return {"ok": False, "error": "اللاعب موقوف بالفعل"}
    player["ban"] = {"reason": reason[:160], "at": time.strftime("%Y-%m-%d %H:%M"),
                     "by": str(user.get("id", "")),
                     "by_name": user.get("first_name") or user.get("username") or ""}
    admin_adjust_log.insert(0, {
        "at": player["ban"]["at"], "kind": "ban",
        "admin": player["ban"]["by"], "admin_name": player["ban"]["by_name"],
        "player": pid, "player_name": player.get("name") or "",
        "money": 0, "points": 0,
        "before_balance": float(player.get("balance", 0)), "before_points": float(player.get("points", 0)),
        "after_balance": float(player.get("balance", 0)), "after_points": float(player.get("points", 0)),
        "note": f"إيقاف: {reason[:120]}",
    })
    del admin_adjust_log[300:]
    _persist("admin-ban")
    _notify_player(pid, f"⚠️ حسابك اتوقف.\nالسبب: {reason}")
    return {"ok": True, "ban": player["ban"]}


@app.post("/api/admin/players/{pid}/unban")
def admin_unban_player(pid: str, user=Depends(admin_user)):
    """فك الإيقاف، وبيتسجل هو كمان."""
    player = players.get(pid)
    if not player:
        return {"ok": False, "error": "اللاعب مش موجود"}
    if not _is_banned(player):
        return {"ok": False, "error": "اللاعب مش موقوف"}
    reason = str((player.get("ban") or {}).get("reason") or "")
    player.pop("ban", None)
    admin_adjust_log.insert(0, {
        "at": time.strftime("%Y-%m-%d %H:%M"), "kind": "unban",
        "admin": str(user.get("id", "")), "admin_name": user.get("first_name") or user.get("username") or "",
        "player": pid, "player_name": player.get("name") or "",
        "money": 0, "points": 0,
        "before_balance": float(player.get("balance", 0)), "before_points": float(player.get("points", 0)),
        "after_balance": float(player.get("balance", 0)), "after_points": float(player.get("points", 0)),
        "note": f"فك الإيقاف (كان: {reason[:100]})",
    })
    del admin_adjust_log[300:]
    _persist("admin-unban")
    _notify_player(pid, "✅ حسابك رجع يشتغل عادي.")
    return {"ok": True}


@app.get("/api/admin/config")
def admin_config(user=Depends(admin_user)):
    """إعدادات اللوحة. الوصول محكوم بـ admin_user."""
    total = sum(max(0, s["weight"]) for s in segments) or 1
    return {
        "state_error": _state_error,
        "settings": {k: v for k, v in settings.items() if k != "admin_password"},
        "segments": [{**s, "kind_text": KIND_TEXT.get(s["kind"], s["kind"]),
                      "percent": round(max(0, s["weight"]) / total * 100, 1)} for s in segments],
        "segment_palette": SEGMENT_PALETTE,
        "messages": messages,
        "message_kinds": MESSAGE_KINDS,
        "tasks": tasks,
        "players": [{"id": pid, "name": p["name"], "balance": p["balance"],
                     "points": p["points"], "spins_left": p["spins_left"], "invites": p["invites"],
                     "banned": _is_banned(p), "ban_reason": str((p.get("ban") or {}).get("reason") or "")}
                    for pid, p in list(players.items())[:10]],
        "me": {"id": str(user.get("id", "")), "name": user.get("first_name") or user.get("username") or ""},
        "channels": forced_channels,
        "channel_gate": channel_gate,
        "withdrawals": _all_withdrawals(),
        "store_items": [_admin_item(i) for i in store_items],
        "redemptions": _all_redemptions(),
        "admin_events": admin_events,
        "adjust_log": admin_adjust_log,
        "action_buttons": action_buttons,
        "bot": {"username": _bot_username(), "webhook": bot_state.get("url") or "",
                "invite_seen": len(invite_seen)},
    }


# ---------------------------------------------------------------------------
# 3.c) أزرار المكافآت اللي الأدمن بيضيفها
# ---------------------------------------------------------------------------
# كل زرار: اسم، نوع المكافأة (جنيه/نقاط)، المبلغ، لونه، ترتيبه، ظاهر ولا لأ،
# وحد الاستخدام. الحد بيتنفّذ على السيرفر بس، عشان العميل مايقدرش يكررها.
ACTION_LIMITS = ("daily", "once", "none")
DEFAULT_ACTION_COLOR = "#f5c75a"


def _action_limit_text(btn: dict) -> str:
    mode = btn.get("limit_mode") or "daily"
    if mode == "once":
        return "مرة واحدة"
    if mode == "none":
        return "من غير حد"
    return f"{int(btn.get('limit_count') or 1)} في اليوم"


def _player_action_buttons(player: dict, uid: str) -> list[dict]:
    """الأزرار اللي بتظهر للاعب، ومعاها لو يقدر يستخدمها دلوقتي."""
    today = time.strftime("%Y-%m-%d")
    claims = player.setdefault("action_claims", {})
    out = []
    for btn in sorted(action_buttons, key=lambda b: (b.get("order") or 0, b.get("id") or 0)):
        if not btn.get("visible", True):
            continue
        rec = claims.get(str(btn["id"])) or {"total": 0, "day": "", "day_count": 0}
        mode = btn.get("limit_mode") or "daily"
        can = True
        if mode == "once" and int(rec.get("total", 0)) >= 1:
            can = False
        if mode == "daily":
            used_today = int(rec.get("day_count", 0)) if rec.get("day") == today else 0
            can = used_today < max(1, int(btn.get("limit_count") or 1))
        out.append({
            "id": btn["id"],
            "label": btn.get("label") or "مكافأة",
            "kind": btn.get("kind") or "points",
            "amount": btn.get("amount") or 0,
            "color": btn.get("color") or DEFAULT_ACTION_COLOR,
            "can_claim": can,
            "limit_text": _action_limit_text(btn),
        })
    return out


class ActionClaim(BaseModel):
    button_id: int


@app.post("/api/action/claim")
def action_claim(body: ActionClaim, state=Depends(current_player), uid: str = Depends(current_uid)):
    """استخدام زرار مكافأة. الحد بيتحقق هنا، مش في المتصفح."""
    _ensure_not_banned(state)
    if not settings.get("action_buttons_live"):
        return {"ok": False, "error": "الأزرار دي لسه مش مفعّلة"}
    btn = next((b for b in action_buttons if int(b.get("id") or 0) == body.button_id), None)
    if not btn or not btn.get("visible", True):
        return {"ok": False, "error": "الزرار مش موجود"}
    today = time.strftime("%Y-%m-%d")
    rec = state.setdefault("action_claims", {}).setdefault(
        str(btn["id"]), {"total": 0, "day": "", "day_count": 0})
    mode = btn.get("limit_mode") or "daily"
    if mode == "once" and int(rec.get("total", 0)) >= 1:
        return {"ok": False, "error": "خدت المكافأة دي قبل كده"}
    if mode == "daily":
        if rec.get("day") != today:
            rec["day"] = today
            rec["day_count"] = 0
        limit = max(1, int(btn.get("limit_count") or 1))
        if int(rec.get("day_count", 0)) >= limit:
            return {"ok": False, "error": "خدت المكافأة دي النهاردة، تعالى بكره"}
    amount = float(btn.get("amount") or 0)
    kind = btn.get("kind") or "points"
    if kind == "cash":
        state["balance"] = round(float(state.get("balance", 0)) + amount, 2)
        state["total_earned"] = round(float(state.get("total_earned", 0)) + amount, 2)
        _log(state, "win", f"مكافأة «{btn.get('label')}»", amount)
    else:
        state["points"] = int(state.get("points", 0)) + int(amount)
        _log(state, "points", f"مكافأة «{btn.get('label')}»", amount)
    rec["total"] = int(rec.get("total", 0)) + 1
    if rec.get("day") == today:
        rec["day_count"] = int(rec.get("day_count", 0)) + 1
    else:
        rec["day"] = today
        rec["day_count"] = 1
    _persist("action-claim")
    return {
        "ok": True,
        "kind": kind,
        "amount": amount,
        "balance": state.get("balance"),
        "points": state.get("points"),
        "buttons": _player_action_buttons(state, uid),
    }


class ActionButtonIn(BaseModel):
    label: str
    kind: Literal["cash", "points"] = "points"
    amount: float = 1
    color: str = DEFAULT_ACTION_COLOR
    order: int = 0
    visible: bool = True
    limit_mode: Literal["daily", "once", "none"] = "daily"
    limit_count: int = 1


@app.post("/api/admin/action-buttons")
def admin_action_button_add(body: ActionButtonIn, user=Depends(admin_user)):
    global next_action_id
    if body.kind not in ("cash", "points"):
        return {"ok": False, "error": "نوع المكافأة مش معروف"}
    btn = {
        "id": next_action_id,
        "label": body.label.strip() or "مكافأة",
        "kind": body.kind,
        "amount": max(0, float(body.amount)),
        "color": (body.color or DEFAULT_ACTION_COLOR).strip(),
        "order": int(body.order),
        "visible": bool(body.visible),
        "limit_mode": body.limit_mode if body.limit_mode in ACTION_LIMITS else "daily",
        "limit_count": max(1, int(body.limit_count)),
    }
    action_buttons.append(btn)
    next_action_id += 1
    _persist("admin-action-add")
    return {"ok": True, "button": btn, "action_buttons": action_buttons}


class ActionButtonUpdate(ActionButtonIn):
    id: int


@app.post("/api/admin/action-buttons/update")
def admin_action_button_update(body: ActionButtonUpdate, user=Depends(admin_user)):
    btn = next((b for b in action_buttons if int(b.get("id") or 0) == body.id), None)
    if not btn:
        return {"ok": False, "error": "الزرار مش موجود"}
    btn.update({
        "label": body.label.strip() or btn.get("label"),
        "kind": body.kind if body.kind in ("cash", "points") else btn.get("kind"),
        "amount": max(0, float(body.amount)),
        "color": (body.color or btn.get("color") or DEFAULT_ACTION_COLOR).strip(),
        "order": int(body.order),
        "visible": bool(body.visible),
        "limit_mode": body.limit_mode if body.limit_mode in ACTION_LIMITS else btn.get("limit_mode"),
        "limit_count": max(1, int(body.limit_count)),
    })
    _persist("admin-action-update")
    return {"ok": True, "button": btn, "action_buttons": action_buttons}


class ActionButtonId(BaseModel):
    id: int


@app.post("/api/admin/action-buttons/delete")
def admin_action_button_delete(body: ActionButtonId, user=Depends(admin_user)):
    before = len(action_buttons)
    action_buttons[:] = [b for b in action_buttons if int(b.get("id") or 0) != body.id]
    if len(action_buttons) == before:
        return {"ok": False, "error": "الزرار مش موجود"}
    for p in players.values():
        (p.get("action_claims") or {}).pop(str(body.id), None)
    _persist("admin-action-delete")
    return {"ok": True, "action_buttons": action_buttons}


class AdminSettings(BaseModel):
    invites_per_spin: int
    min_withdraw: float
    double_max_bonus: int = 100
    invite_daily_cap: int = 20
    sound_tap: bool = True
    sound_spin: bool = True
    action_buttons_live: bool = False
    welcome_text: str = ""


@app.post("/api/admin/settings")
def admin_settings(body: AdminSettings, user=Depends(admin_user)):
    settings["invites_per_spin"] = max(1, body.invites_per_spin)
    settings["min_withdraw"] = max(1, body.min_withdraw)
    settings["double_max_bonus"] = max(1, body.double_max_bonus)
    settings["invite_daily_cap"] = max(1, body.invite_daily_cap)
    settings["sound_tap"] = bool(body.sound_tap)
    settings["sound_spin"] = bool(body.sound_spin)
    settings["action_buttons_live"] = bool(body.action_buttons_live)
    if body.welcome_text.strip():
        settings["welcome_text"] = body.welcome_text.strip()
    _persist("admin-settings")
    return {"ok": True, "settings": {k: v for k, v in settings.items() if k != "admin_password"}}


class SegmentIn(BaseModel):
    label: str
    kind: Literal["cash", "points", "spin", "nothing", "double"] = "cash"
    value: float
    weight: float
    color: str = ""


class SegmentsIn(BaseModel):
    segments: list[SegmentIn]


@app.post("/api/admin/segments")
def admin_segments(body: SegmentsIn, user=Depends(admin_user)):
    """تعريف العجلة من اللوحة: إضافة/تعديل/حذف قطاع، والنوع والقيمة والوزن."""
    global segments
    if len(body.segments) < 2:
        return {"ok": False, "error": "لازم يكون فيه قطاعين على الأقل"}
    if len(body.segments) > 16:
        return {"ok": False, "error": "أقصى عدد قطاعات 16"}
    total = sum(max(0.0, float(x.weight)) for x in body.segments)
    if total <= 0:
        return {"ok": False, "error": "مجموع الأوزان لازم يكون أكبر من صفر"}
    segments = [
        {
            "label": x.label.strip() or "جايزة",
            "kind": x.kind if x.kind in ("cash", "points", "spin", "nothing", "double") else "cash",
            "value": max(0.0, float(x.value)),
            "weight": max(0.0, float(x.weight)),
            "color": _clean_color(x.color, _default_color_for(i, x.kind)),
        }
        for i, x in enumerate(body.segments)
    ]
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


class ChannelIn(BaseModel):
    chat: str
    title: str = ""
    kind: Literal["verified", "open"] = "verified"


@app.post("/api/admin/channels")
def admin_add_channel(body: ChannelIn, user=Depends(admin_user)):
    """إضافة قناة اشتراك إجباري: @username أو رقم القناة.

    kind = verified → البوت بيتأكد من الاشتراك بـ getChatMember (لازم يكون أدمن)
    kind = open     → التطبيق بيعرض زرار اشتراك وبس، من غير أي تحقق
    """
    global next_channel_id
    chat = _channel_ref(body.chat)
    if not chat:
        raise HTTPException(status_code=400, detail="اكتب @اسم القناة أو رقمها")
    if any(c["chat"].lower() == chat.lower() for c in forced_channels):
        raise HTTPException(status_code=400, detail="القناة دي مضافة خلاص")
    forced_channels.append({
        "id": next_channel_id,
        "chat": chat,
        "title": (body.title or "").strip() or chat,
        "kind": body.kind,
    })
    next_channel_id += 1
    _persist("admin-channel-add")
    return {"ok": True, "channels": forced_channels}


@app.delete("/api/admin/channels/{channel_id}")
def admin_delete_channel(channel_id: int, user=Depends(admin_user)):
    for i, ch in enumerate(forced_channels):
        if ch["id"] == channel_id:
            forced_channels.pop(i)
            _CHANNEL_CACHE.clear()
            _persist("admin-channel-del")
            return {"ok": True, "channels": forced_channels}
    raise HTTPException(status_code=404, detail="القناة مش موجودة")


class GateIn(BaseModel):
    enabled: bool


@app.post("/api/admin/channel-gate")
def admin_channel_gate(body: GateIn, user=Depends(admin_user)):
    """فتح/قفل شرط الاشتراك في القنوات."""
    channel_gate["enabled"] = bool(body.enabled)
    _persist("admin-channel-gate")
    return {"ok": True, "channel_gate": channel_gate}


# ---------------------------------------------------------------------------
# 3.b) إدارة طلبات السحب
# ---------------------------------------------------------------------------
class WithdrawDecision(BaseModel):
    action: Literal["approve", "paid", "reject"] = "approve"
    reason: str = ""          # سبب الرفض اللي بيكتبه الأدمن


def _withdraw_message(kind: str, w: dict, reason: str = "") -> dict:
    """رسالة السحب من بيانات الطلب نفسه، مش من نص ثابت."""
    amount = f"{float(w.get('amount') or 0):.2f}"
    return _message(
        kind,
        amount=amount,
        method=w.get("method") or "-",
        address=w.get("phone") or "-",
        reason=reason or "مفيش سبب مكتوب",
        # قسم الشكاوى لسه مش موجود، فبنقول له يكلم الأدمن بدل ما نحيله لحاجة مش موجودة
        help="لو حصلت أي مشكلة في السحب، كلم الأدمن.",
    )


@app.post("/api/admin/withdrawals/{wid}/decision")
def admin_withdraw_decision(wid: int, body: WithdrawDecision, user=Depends(admin_user)):
    """قرار الأدمن على طلب سحب. الدفع نفسه بيحصل بره التطبيق — هنا بنسجل بس."""
    for pid, player in players.items():
        for w in player.get("withdrawals", []):
            if w["id"] != wid:
                continue
            if w["status"] in ("paid", "rejected"):
                return {"ok": False, "error": "الطلب ده اتقفل خلاص"}
            if body.action == "approve":
                w["status"] = "approved"
                m = _withdraw_message("withdraw_accepted", w)
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            elif body.action == "paid":
                w["status"] = "paid"
            elif body.action == "reject":
                w["status"] = "rejected"
                player["balance"] = round(player["balance"] + w["amount"], 2)
                _log(player, "withdraw", f"طلب سحب {w['amount']:g} جنيه اترفض — رجع للرصيد", w["amount"])
                m = _withdraw_message("withdraw_rejected", w, reason=(body.reason or "").strip())
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            w["decided_at"] = time.strftime("%Y-%m-%d %H:%M")
            if body.reason:
                w["reason"] = body.reason.strip()
            if body.action == "paid":
                m = _message("withdraw_paid", amount=f"{w['amount']:g}")
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            _persist("admin-withdraw")
            return {"ok": True, "withdrawal": w, "balance": player["balance"]}
    raise HTTPException(status_code=404, detail="الطلب مش موجود")


# ---------------------------------------------------------------------------
# 3.c) إدارة المتجر (عناصر + طلبات استبدال)
# ---------------------------------------------------------------------------
def _mask_code(code: str) -> str:
    """الكود مش بيظهر كامل في اللوحة بعد ما يتخزن."""
    code = code or ""
    if len(code) <= 4:
        return "•" * len(code)
    return "•" * (len(code) - 4) + code[-4:]


def _admin_item(item: dict) -> dict:
    codes = item.get("codes", [])
    data = {k: v for k, v in item.items() if k not in ("codes", "image")}
    if item.get("has_image"):
        data["image_url"] = f"/api/store/image/{item['id']}?v={item.get('image_version', '1')}"
    data["codes_left"] = _stock_left(item)
    data["codes_total"] = len(codes)
    data["codes_preview"] = [
        {"masked": _mask_code(c.get("code", "")), "used": bool(c.get("used_by")), "at": c.get("used_at", "")}
        for c in codes[:30]
    ]
    return data


def _all_withdrawals() -> list[dict]:
    out = []
    for pid, player in players.items():
        for w in player.get("withdrawals", []):
            out.append({**w, "user_id": pid, "user_name": player.get("name", "")})
    out.sort(key=lambda x: x["id"], reverse=True)
    return out[:50]


def _all_redemptions() -> list[dict]:
    out = []
    for pid, player in players.items():
        for r in player.get("redemptions", []):
            out.append({**r, "user_id": pid, "user_name": player.get("name", "")})
    out.sort(key=lambda x: x["id"], reverse=True)
    return out[:50]


class ItemIn(BaseModel):
    title: str
    desc: str = ""
    image: str = ""
    price: int = 100
    kind: Literal["code", "manual"] = "manual"
    stock: int = -1
    codes: str = ""


@app.post("/api/admin/store/items")
def admin_add_item(body: ItemIn, user=Depends(admin_user)):
    """إضافة عنصر للمتجر. لو نوعه كود: الأكواد بتتلزق سطر لكل كود."""
    global next_item_id
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="اكتب اسم العنصر")
    image = (body.image or "").strip()
    if len(image) > MAX_IMAGE_CHARS:
        raise HTTPException(status_code=400, detail="الصورة كبيرة — صوّرها تاني أو صغّرها")
    codes = []
    if body.kind == "code":
        codes = [c.strip() for c in (body.codes or "").splitlines() if c.strip()]
        if not codes:
            raise HTTPException(status_code=400, detail="لازم تلزق الأكواد، كود في كل سطر")
    item = {
        "id": next_item_id,
        "title": title,
        "desc": (body.desc or "").strip(),
        "has_image": False,
        "image_version": "",
        "price": max(1, int(body.price)),
        "kind": body.kind,
        "stock": int(body.stock),
        "visible": True,
        "created_at": time.strftime("%Y-%m-%d %H:%M"),
        "codes": [{"code": c, "used_by": None, "used_at": "", "redemption_id": None} for c in codes],
    }
    next_item_id += 1
    store_items.append(item)
    if image:
        version = _save_item_image(item["id"], image)
        if version:
            item["has_image"] = True
            item["image_version"] = version
    _persist("admin-item-add")
    return {"ok": True, "item": _admin_item(item)}


class ItemPatch(BaseModel):
    title: str | None = None
    desc: str | None = None
    image: str | None = None
    price: int | None = None
    stock: int | None = None
    visible: bool | None = None
    add_codes: str = ""


@app.patch("/api/admin/store/items/{item_id}")
def admin_edit_item(item_id: int, body: ItemPatch, user=Depends(admin_user)):
    item = next((i for i in store_items if i["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="العنصر مش موجود")
    if body.title is not None and body.title.strip():
        item["title"] = body.title.strip()
    if body.desc is not None:
        item["desc"] = body.desc.strip()
    if body.image is not None and body.image.strip():
        if len(body.image) > MAX_IMAGE_CHARS:
            raise HTTPException(status_code=400, detail="الصورة كبيرة")
        version = _save_item_image(item["id"], body.image)
        if version:
            item["has_image"] = True
            item["image_version"] = version
    if body.price is not None:
        item["price"] = max(1, int(body.price))
    if body.stock is not None:
        item["stock"] = int(body.stock)
    if body.visible is not None:
        item["visible"] = bool(body.visible)
    if body.add_codes:
        new_codes = [c.strip() for c in body.add_codes.splitlines() if c.strip()]
        existing = {c["code"] for c in item.get("codes", [])}
        for c in new_codes:
            if c not in existing:
                item.setdefault("codes", []).append({"code": c, "used_by": None, "used_at": "", "redemption_id": None})
    _persist("admin-item-edit")
    return {"ok": True, "item": _admin_item(item)}


@app.delete("/api/admin/store/items/{item_id}")
def admin_delete_item(item_id: int, user=Depends(admin_user)):
    for i, item in enumerate(store_items):
        if item["id"] == item_id:
            store_items.pop(i)
            _drop_item_image(item_id)
            _persist("admin-item-del")
            return {"ok": True, "items": [_admin_item(x) for x in store_items]}
    raise HTTPException(status_code=404, detail="العنصر مش موجود")


class RedeemDecision(BaseModel):
    action: Literal["approve", "deliver", "reject"] = "approve"


@app.post("/api/admin/store/redemptions/{rid}/decision")
def admin_redeem_decision(rid: int, body: RedeemDecision, user=Depends(admin_user)):
    """قرار الأدمن على طلب استبدال. الرفض بيرجّع النقاط."""
    for pid, player in players.items():
        for r in player.get("redemptions", []):
            if r["id"] != rid:
                continue
            if r["status"] == "rejected":
                return {"ok": False, "error": "الطلب ده اترفض خلاص"}
            if body.action == "reject":
                r["status"] = "rejected"
                player["points"] += r["points"]
                _log(player, "store", f"طلب «{r['item_title']}» اترفض — رجعت {r['points']} نقطة", r["points"])
                m = _message("store_rejected", item=r["item_title"], N=r["points"])
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            elif body.action == "approve":
                r["status"] = "approved"
            else:
                r["status"] = "delivered"
                m = _message("store_delivered", item=r["item_title"])
                _notify_player(pid, f"{m['title']}\n{m['text']}")
            r["decided_at"] = time.strftime("%Y-%m-%d %H:%M")
            _persist("admin-redeem")
            return {"ok": True, "redemption": r, "points": player["points"]}
    raise HTTPException(status_code=404, detail="الطلب مش موجود")


class NewTask(BaseModel):
    title: str
    type: Literal["subscribe", "download", "interact", "proof"] = "interact"
    reward_kind: Literal["spin", "money", "points"] = "spin"
    reward_value: float = 1
    channel: str = ""          # لمهام الاشتراك بس


@app.post("/api/admin/tasks")
def admin_add_task(body: NewTask, user=Depends(admin_user)):
    global next_task_id
    if not body.title.strip():
        return {"ok": False, "error": "اكتب اسم المهمة"}
    if body.type == "subscribe" and not (body.channel or "").strip():
        return {"ok": False, "error": "مهمة الاشتراك محتاجة قناة (@username أو رقمها)"}
    task = {
        "id": next_task_id,
        "title": body.title.strip(),
        "type": body.type,
        "reward_kind": body.reward_kind,
        "reward_value": body.reward_value,
        "done": False,
    }
    if body.type == "subscribe":
        task["channel"] = _channel_ref(body.channel)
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
    if _state_error:
        return JSONResponse(status_code=503, content={"ok": False, "state_load": "failed"})
    return {"ok": True, "state_load": "ok"}


@app.get("/static/{name}")
def static_file(name: str):
    """بنقدّم ملفات الواجهة من فولدر المشروع، وبس الملفات المسموح بيها."""
    if name not in ASSETS:
        raise HTTPException(status_code=404, detail="مش موجود")
    return FileResponse(STATIC_DIR / name)


@app.on_event("startup")
async def on_startup():
    """أول ما السيرفر يقوم: نحمّل الحالة المحفوظة ونشغّل دورة النسخ."""
    if store.enabled():
        _load_state()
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
