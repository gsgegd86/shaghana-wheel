/* عجلة عجلة الحظ — منطق الصفحة
   - بيبني العجلة من القطاعات اللي جاية من السيرفر
   - بيلف بالحركة وبيوقف على القطاع اللي السيرفر اختاره
   - المهام والدعوات والمتجر بتيجي من السيرفر (لوحة الإدارة هي اللي بتحددها)
*/

const SPIN_MS = 4600;          // مدة اللفة
const SPIN_TURNS = 6;          // لفات كاملة قبل ما توقف

const $ = (id) => document.getElementById(id);

/* تليجرام: لو التطبيق مفتوح جوه تليجرام، بنبعت initData مع كل طلب،
   والسيرفر هو اللي بيتحقق منها ويطلع منها هوية اللاعب. */
const TG = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (TG) {
  TG.ready();
  TG.expand();
  try { TG.setHeaderColor("#0b0a10"); } catch (e) {}
}
const INIT_DATA = TG && TG.initData ? TG.initData : "";

/* ---------------- الأصوات ---------------- */
const SOUNDS = {
  tap: new Audio("/static/tap.mp3"),
  spin: new Audio("/static/spin.mp3"),
};
SOUNDS.tap.preload = "auto";
SOUNDS.spin.preload = "auto";

function playSound(name) {
  const on = name === "tap" ? state.sound_tap : state.sound_spin;
  if (!on) return;
  const audio = SOUNDS[name];
  if (!audio) return;
  try {
    audio.currentTime = 0;
    audio.play().catch(() => {});
  } catch (e) {
    /* بعض المتصفحات بتمنع الصوت من غير دوسة — مش مشكلة */
  }
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Telegram-Init-Data": INIT_DATA,
      ...(options.headers || {}),
    },
  });
  if (res.status === 401) {
    showGate();
    throw new Error("unauthorized");
  }
  if (res.status === 503) {
    // البيانات مش محمّلة على السيرفر: منعرضش أصفار كدب، بنقول المشكلة بصراحة
    showStateDown();
    throw new Error("state_down");
  }
  return res;
}

function showStateDown() {
  if (document.getElementById("stateDown")) return;
  const el = document.createElement("div");
  el.id = "stateDown";
  el.className = "gate";
  el.innerHTML = '<div class="gate-card">' +
    '<span class="brand-mark">ش</span>' +
    '<h2>مشكلة مؤقتة</h2>' +
    '<p>مش قادرين نحمّل بياناتك دلوقتي، ومفيش أي حاجة هتتغير لحد ما ترجع.</p>' +
    '<button class="primary-btn" type="button" onclick="location.reload()">جرّب تاني</button>' +
    '</div>';
  document.body.appendChild(el);
}

function showGate() {
  if (document.getElementById("gate")) return;
  const gate = document.createElement("div");
  gate.id = "gate";
  gate.className = "gate";
  gate.innerHTML = '<div class="gate-card">' +
    '<span class="brand-mark">ش</span>' +
    '<h2>افتح التطبيق من تليجرام</h2>' +
    '<p>العجلة شغالة جوه بوت تليجرام، وكل حساب ليه رصيده ولفاته.</p>' +
    '</div>';
  document.body.appendChild(gate);
}

let state = {
  balance: 0, points: 0, total_earned: 0, spins_left: 0, invites: 0,
  invites_per_spin: 3, tasks: [], history: [], channels: [],
  withdrawals: [], redemptions: [],
};
let segAngle = 45;
let rotation = 0;
let spinning = false;
let method = "فودافون كاش";
let store = { items: [], points: 0, redemptions: [] };

const STATUS_TEXT = {
  pending: "مستني الموافقة",
  approved: "اتوافق عليه",
  paid: "اتدفع",
  delivered: "اتسلّم",
  rejected: "مرفوض",
};

/* ---------------- بناء العجلة ---------------- */
function polar(cx, cy, r, deg) {
  const rad = ((deg - 90) * Math.PI) / 180;
  return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
}

/* ألوان القطاعات: دهبي للنقاط، أخضر للفلوس، أحمر لحظ أوفر */
const SEG_COLORS = {
  gold: ["#F3C25C", "#E3A63A"],
  green: ["#2AA36B", "#1E8A58"],
  red: ["#C0392B", "#A32B21"],
  blue: ["#3E6BE0", "#2F55BE"],
};

function segPalette(kind, i) {
  if (kind === "nothing") return { fill: SEG_COLORS.red[i % 2], ink: "#fff0ee" };
  if (kind === "spin") return { fill: SEG_COLORS.blue[i % 2], ink: "#eaf0ff" };
  if (kind === "points") return { fill: SEG_COLORS.gold[i % 2], ink: "#2a1d02" };
  if (kind === "cash") {
    // لو كل القطاعات فلوس، بنبدّل دهبي وأخضر عشان العجلة تفضل مقروءة
    const allCash = (state.segment_kinds || []).every((k) => k === "cash");
    return allCash && i % 2 === 0
      ? { fill: SEG_COLORS.gold[0], ink: "#2a1d02" }
      : { fill: SEG_COLORS.green[i % 2], ink: "#f2fff8" };
  }
  return { fill: SEG_COLORS.gold[i % 2], ink: "#2a1d02" };
}

/* لون النص على القطاع: بنحسب سطوع اللون ونختار أغمق/أفتح نص حسب التباين،
   عشان الأسود والدهبي في نفس العجلة يفضلوا مقروءين. */
function _srgbToLin(c) {
  const v = c / 255;
  return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}
function _hexToRgb(hex) {
  let h = String(hex || "").trim().replace("#", "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  if (h.length !== 6 || !/^[0-9a-f]{6}$/i.test(h)) return null;
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}
function luminance(hex) {
  const rgb = _hexToRgb(hex);
  if (!rgb) return 0.5;
  return 0.2126 * _srgbToLin(rgb[0]) + 0.7152 * _srgbToLin(rgb[1]) + 0.0722 * _srgbToLin(rgb[2]);
}
function _contrast(l1, l2) {
  const a = Math.max(l1, l2), b = Math.min(l1, l2);
  return (a + 0.05) / (b + 0.05);
}
const INK_LIGHT = "#FFFDF6";
const INK_DARK = "#14121A";
function contrastInk(hex) {
  const L = luminance(hex);
  const onLight = _contrast(L, luminance(INK_DARK));
  const onDark = _contrast(L, luminance(INK_LIGHT));
  return onLight >= onDark ? INK_DARK : INK_LIGHT;
}

function segFill(color, kind, i) {
  const rgb = _hexToRgb(color);
  if (rgb) return color;
  return segPalette(kind, i).fill;
}

function buildWheel(labels, kinds, colors) {
  const cx = 160, cy = 160, R = 150;
  const n = labels.length || 8;
  segAngle = 360 / n;
  let svg = "";

  labels.forEach((label, i) => {
    const kind = (kinds && kinds[i]) || (i % 2 === 0 ? "points" : "nothing");
    const a1 = i * segAngle;
    const a2 = a1 + segAngle;
    const [x1, y1] = polar(cx, cy, R, a1);
    const [x2, y2] = polar(cx, cy, R, a2);
    const fill = segFill(colors && colors[i], kind, i);
    const pal = { fill, ink: contrastInk(fill) };
    svg += `<path d="M${cx} ${cy} L${x1.toFixed(2)} ${y1.toFixed(2)} A${R} ${R} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z"
              fill="${pal.fill}" stroke="rgba(11,10,16,.85)" stroke-width="1.5"/>`;

    const mid = a1 + segAngle / 2;
    const flip = mid > 95 && mid < 265 ? 180 : 0;
    svg += `<text x="${cx}" y="${cy - R * 0.66}" transform="rotate(${mid} ${cx} ${cy}) rotate(${flip} ${cx} ${cy - R * 0.66})"
              text-anchor="middle" dominant-baseline="middle"
              font-family="Cairo, system-ui, sans-serif" font-size="${label.length > 9 ? 10.5 : label.length > 7 ? 11.5 : 13}" font-weight="800"
              fill="${pal.ink}">${label}</text>`;
  });

  svg += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="none" stroke="var(--gold)" stroke-opacity=".65" stroke-width="5"/>`;
  svg += `<circle cx="${cx}" cy="${cy}" r="${R - 9}" fill="none" stroke="rgba(255,255,255,.08)" stroke-width="1"/>`;
  $("wheel").innerHTML = svg;
}

/* ---------------- عرض الحالة ---------------- */
const REWARD_TEXT = {
  spin: (v) => `+${v} لفة`,
  money: (v) => `+${v} جنيه`,
  points: (v) => `+${v} نقطة`,
};
const TYPE_TEXT = { subscribe: "اشتراك", download: "تحميل", interact: "تفاعل" };

function _when(ts) {
  const d = new Date((ts || 0) * 1000);
  if (!ts) return "";
  const days = Math.floor((Date.now() - d.getTime()) / 86400000);
  if (days <= 0) return "النهاردة";
  if (days === 1) return "امبارح";
  if (days < 7) return `قبل ${days} أيام`;
  return `${d.getDate()}/${d.getMonth() + 1}`;
}

function renderInviteHistory() {
  const list = $("inviteHistory");
  if (!list) return;
  const rows = state.invite_history || [];
  if (!rows.length) {
    list.innerHTML = `<li class="ih-empty">لسه مفيش دعوات — ابعت لينكك وهتلاقي اللي دخل هنا</li>`;
    return;
  }
  list.innerHTML = rows
    .map((r) => {
      const done = r.state === "done";
      return `<li class="ih-row">
        <span class="ih-dot ${done ? "is-done" : "is-pending"}"></span>
        <span class="ih-name">${r.name || "صاحبك"}</span>
        <span class="ih-when">${_when(r.at)}</span>
        <span class="ih-state ${done ? "is-done" : "is-pending"}">${done ? "مكتملة" : "مستنية"}</span>
      </li>`;
    })
    .join("");
}

function renderTasks() {
  const list = $("taskList");
  if (!state.tasks || !state.tasks.length) {
    list.innerHTML = `<li class="task-empty">مفيش مهام دلوقتي — تابعنا قريب</li>`;
    return;
  }
  list.innerHTML = state.tasks
    .map((t) => {
      const reward = (REWARD_TEXT[t.reward_kind] || REWARD_TEXT.points)(t.reward_value);
      const pending = t.status === "pending_review";
      const locked = t.status === "locked";
      let action = "";
      if (t.done) {
        action = `<button type="button" class="ghost-btn done" disabled>خلصت</button>`;
      } else if (pending) {
        action = `<button type="button" class="ghost-btn" disabled>تحت المراجعة</button>`;
      } else if (locked) {
        action = `<button type="button" class="ghost-btn" disabled>مقفولة</button>`;
      } else if (t.type === "subscribe") {
        action = `<div class="task-actions">
            <a class="ghost-btn" href="${t.link || "#"}" target="_blank" rel="noopener">اشترك</a>
            <button type="button" class="ghost-btn verify" data-task="${t.id}">تحقق</button>
          </div>`;
      } else if (t.type === "proof") {
        action = `<a class="ghost-btn" href="${botLink()}" target="_blank" rel="noopener">ابعت صورة للبوت</a>`;
      } else {
        action = `<button type="button" class="ghost-btn" data-task="${t.id}">ابدأ</button>`;
      }
      const note = t.reason && t.status !== "done" ? `<span class="task-note">${t.reason}</span>` : "";
      return `<li class="task-card">
        <div>
          <b>${t.title}</b>
          <span>${TYPE_TEXT[t.type] || "مهمة"}</span>
          <span class="t-reward">${reward}</span>
          ${note}
        </div>
        ${action}
      </li>`;
    })
    .join("");

  list.querySelectorAll("[data-task]").forEach((b) => {
    if (!b.disabled) b.addEventListener("click", () => doTask(b.dataset.task));
  });
}

let startDone = false;

/* شاشة القنوات: بتظهر قبل العجلة، وكلامها مش إجباري */
function renderStart() {
  const scr = $("startScreen");
  const list = $("playerChannels");
  if (!scr || !list) return;
  const chans = state.channels || [];
  const g = state.gate || {};
  const blocked = !!(g.enabled && !g.pass);
  const show = !blocked && !startDone && chans.length > 0;
  scr.classList.toggle("is-open", show);

  list.innerHTML = chans
    .map((c) => {
      const verified = c.kind === "verified";
      const label = verified ? "رسمية" : "اختيارية";
      const note = verified
        ? "التابعين ليها بياخدوا لفة زيادة."
        : "تابعها لو حبيت، مش شرط.";
      const btn = c.link
        ? `<a class="ghost-btn ch-link" href="${c.link}" target="_blank" rel="noopener">تابع</a>`
        : "";
      return `<li class="ch-row">
        <div>
          <b>${c.title}</b>
          <span class="ch-note ${verified ? "is-verified" : "is-open"}">${label} — ${note}</span>
        </div>
        ${btn}
      </li>`;
    })
    .join("");
}

function renderWithdrawals() {
  const list = $("withdrawList");
  const rows = state.withdrawals || [];
  if (!rows.length) {
    list.innerHTML = `<li class="empty">مفيش طلبات سحب</li>`;
    return;
  }
  list.innerHTML = rows
    .map((w) => `<li>
      <span>${w.amount} جنيه · ${w.method}<br><small class="muted">${w.at}</small></span>
      <span class="status st-${w.status}">${STATUS_TEXT[w.status] || w.status}</span>
    </li>`)
    .join("");
}

function renderStore() {
  $("storePoints").textContent = state.points;
  const list = $("storeList");
  const items = store.items || [];
  if (!items.length) {
    list.innerHTML = `<li class="task-empty">المتجر فاضي دلوقتي</li>`;
  } else {
    list.innerHTML = items
      .map((it) => {
        const out = it.stock_left <= 0;
        const short = Math.max(0, Number(it.price || 0) - Number(state.points || 0));
        const poor = short > 0;
        const img = it.image
          ? `<img src="${it.image}" alt="${it.title}" loading="lazy" />`
          : `<span class="no-img">ش</span>`;
        const stockTxt = out
          ? "خلص من المخزن"
          : (it.kind === "code" ? "كود جاهز" : "بيتجهز بعد الموافقة");
        const btnTxt = out ? "خلص" : poor ? `ناقصك ${short} نقطة` : "استبدل";
        return `<li class="store-item ${out ? "is-out" : ""} ${poor && !out ? "is-short" : ""}">
          ${img}
          <b>${it.title}</b>
          ${it.desc ? `<span class="store-desc">${it.desc}</span>` : ""}
          <span class="store-price">${it.price} نقطة</span>
          <span class="store-stock">${stockTxt}</span>
          <button type="button" class="primary-btn store-btn" data-buy="${it.id}" ${out || poor ? "disabled" : ""}>
            ${btnTxt}
          </button>
        </li>`;
      })
      .join("");
    list.querySelectorAll("[data-buy]").forEach((b) => b.addEventListener("click", () => redeem(b.dataset.buy)));
  }

  const mine = state.redemptions || [];
  $("myRedemptions").innerHTML = mine.length
    ? mine
        .map((r) => `<li>
          <span>${r.item_title}<br><small class="muted">${r.at} · ${r.points} نقطة</small></span>
          <span class="status st-${r.status}">${STATUS_TEXT[r.status] || r.status}</span>
        </li>`)
        .join("")
    : `<li class="empty">لسه مطلبتش حاجة</li>`;
}

let inviteWinShownAt = 0;
let sheetIsInviteWin = false;

function maybeShowInviteWin(win, need) {
  if (!win || !win.at || win.at === inviteWinShownAt) return;
  inviteWinShownAt = win.at;
  sheetIsInviteWin = true;
  showSheet(
    "spin",
    "مبروك! كسبت لفة",
    `كمّلت ${need} دعوات موثّقة، واللفة بقت في حسابك (${win.spins || state.spins_left} لفة متاحة). عدادك رجع من أول وجديد.`
  );
  try { if (navigator.vibrate) navigator.vibrate(40); } catch (e) {}
}

async function ackInviteWin() {
  state.invite_win = null;
  render();
  try {
    await api("/api/invite/seen", { method: "POST", body: "{}" });
  } catch (e) {
    /* لو الشبكة قطعت، العلامة بتفضل على السيرفر وهتظهر تاني */
  }
}

function render() {
  renderGate();
  renderStart();
  renderActions();
  const b = Number(state.balance || 0).toFixed(2);
  const earned = Number(state.total_earned != null ? state.total_earned : state.balance || 0).toFixed(2);
  $("balance").textContent = b;
  $("balanceWallet").textContent = b;
  $("balanceAccount").textContent = b;
  $("totalEarned").textContent = earned;
  $("earnedAccount").textContent = earned;
  $("points").textContent = state.points;
  $("pointsAccount").textContent = state.points;
  $("storePoints").textContent = state.points;
  $("spins").textContent = state.spins_left;
  $("spinsAccount").textContent = state.spins_left;
  $("userName").textContent = state.name || "عمرو";
  $("minWithdrawNote").textContent = state.min_withdraw || 20;
  $("spinBtn").disabled = state.spins_left <= 0 || spinning;

  const need = state.invites_per_spin || 3;
  const win = state.invite_win || null;
  // العداد بيرجع صفر بعد اللفة، بس طول ما الاحتفال لسه ما اتشافش بنوريه مكمّل
  const done = win ? need : state.invites % need;
  $("invites").textContent = done;
  $("invitesNeed").textContent = need;
  $("invitesBar").style.width = `${Math.min(100, (done / need) * 100)}%`;
  $("invitesBar").classList.toggle("is-full", !!win);
  const card = document.querySelector(".invites-card");
  if (card) card.classList.toggle("is-celebrating", !!win);
  const hint = $("invitesHint");
  if (hint) hint.textContent = win ? "مبروك! كسبت لفة" : "كل ما تكمّلهم تاخد لفة";
  maybeShowInviteWin(win, need);

  renderInviteHistory();
  renderTasks();
  renderStart();
  renderWithdrawals();
  renderStore();

  const list = $("history");
  if (!state.history || !state.history.length) {
    list.innerHTML = `<li class="empty">لسه مفيش حركات</li>`;
    return;
  }
  list.innerHTML = state.history
    .map((h) => {
      const cls = h.amount > 0 ? "plus" : h.amount < 0 ? "minus" : "zero";
      const sign = h.amount > 0 ? "+" : h.amount < 0 ? "−" : "";
      const val = h.amount === 0 ? "" : `${sign}${Math.abs(h.amount)}`;
      return `<li><span>${h.text}</span><span class="amt ${cls}">${val}</span></li>`;
    })
    .join("");
}

async function loadState() {
  const res = await api("/api/state");
  const data = await res.json();
  state = { ...state, ...data };
  document.body.dataset.theme = data.theme || "gold";
  if (data.banned) {
    showBan(data.reason || "");
    return;
  }
  buildWheel(data.segments, data.segment_kinds, data.segment_colors);
  render();
}

function showBan(reason) {
  const scr = $("banScreen");
  if (!scr) return;
  $("banReason").textContent = reason || "من غير سبب مكتوب.";
  scr.classList.add("is-open");
  document.body.classList.add("is-banned");
  const gate = $("gateScreen");
  if (gate) gate.classList.remove("is-open");
}

function botLink() {
  const user = state.invite_link || "";
  const m = user.match(/t\.me\/([^?]+)/i);
  return m ? `https://t.me/${m[1]}` : "https://t.me/ShaghanaRewardsBot";
}

function renderGate() {
  const screen = $("gateScreen");
  if (!screen) return;
  const g = state.gate || {};
  const show = !!(g.enabled && !g.pass);
  screen.classList.toggle("is-open", show);
  if (show) {
    const st = $("startScreen");
    if (st) st.classList.remove("is-open");
  }
  if (!show) return;
  const rows = g.channels || [];
  $("gateRows").innerHTML = rows.length
    ? rows
        .map((c) => {
          const name = (c.title || c.chat || "").trim();
          const initial = name.replace(/^@/, "").slice(0, 1) || "•";
          const handle = (c.username || c.chat || "").replace(/^@/, "");
          return `<li class="gate-row ${c.joined ? "is-joined" : ""}">
            <span class="gate-avatar" aria-hidden="true">${initial}</span>
            <div class="gate-info">
              <b>${name}</b>
              <span class="gate-user" dir="ltr">${handle.startsWith("-") ? "قناة خاصة" : "@" + handle}</span>
            </div>
            ${
              c.joined
                ? `<span class="gate-done">&#10003; مشترك</span>`
                : `<a class="gate-btn" href="${c.link || "#"}" target="_blank" rel="noopener">اشترك</a>`
            }
          </li>`;
        })
        .join("")
    : `<li class="gate-row"><span class="muted">مفيش قنوات متاحة دلوقتي</span></li>`;

  const note = $("gateNote");
  const broken = g.broken || [];
  if (broken.length) {
    note.hidden = false;
    note.textContent = `مش قادر أتأكد من «${broken[0].title}»: ${broken[0].error} — كلّم الأدمن.`;
  } else {
    note.hidden = true;
  }
}

let gateBusy = false;

async function verifyGate() {
  const btn = $("gateContinue");
  if (gateBusy) return;
  gateBusy = true;
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/gate/verify", {
      method: "POST",
      body: JSON.stringify({ name: state.name || "" }),
    });
    const data = await res.json();
    state.gate = {
      enabled: data.enabled,
      pass: data.pass,
      channels: data.channels,
      blocking: data.blocking,
      broken: data.broken,
    };
    renderGate();
    if (data.pass) await refresh();
  } finally {
    gateBusy = false;
    if (btn) btn.disabled = false;
  }
}

/* رجع من القناة؟ بنعيد الفحص على طول من غير ما يقفل التطبيق ويفتحه */
function gateRecheckOnReturn() {
  const again = () => {
    const g = state.gate || {};
    if (!g.enabled || g.pass) return;
    const screen = $("gateScreen");
    if (!screen || !screen.classList.contains("is-open")) return;
    verifyGate();
  };
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") again();
  });
  window.addEventListener("focus", again);
}

function renderActions() {
  const row = $("actionRow");
  if (!row) return;
  const btns = state.action_buttons || [];
  if (!btns.length) {
    row.hidden = true;
    row.innerHTML = "";
    return;
  }
  row.hidden = false;
  row.innerHTML = btns
    .map((b) => {
      const amount = b.kind === "cash" ? `+${b.amount} جنيه` : `+${b.amount} نقطة`;
      return `<button type="button" class="action-btn ${b.can_claim ? "" : "is-used"}"
        data-action="${b.id}" ${b.can_claim ? "" : "disabled"}
        style="--btn-color:${b.color || "#f5c75a"}">
        <span class="action-label">${b.label}</span>
        <span class="action-amount">${amount}</span>
        <span class="action-limit">${b.can_claim ? b.limit_text : "استخدمته"}</span>
      </button>`;
    })
    .join("");
  row.querySelectorAll("[data-action]").forEach((el) =>
    el.addEventListener("click", () => claimAction(el.dataset.action))
  );
}

async function claimAction(id) {
  playSound("tap");
  const res = await api("/api/action/claim", {
    method: "POST",
    body: JSON.stringify({ button_id: Number(id) }),
  });
  const data = await res.json();
  if (!data.ok) {
    showSheet("nothing", "مش دلوقتي", data.error || "جرّب تاني بعد شوية.");
    return;
  }
  state.balance = data.balance;
  state.points = data.points;
  state.action_buttons = data.buttons || state.action_buttons;
  render();
  renderActions();
  const msg =
    data.kind === "cash"
      ? `خدت ${data.amount} جنيه على رصيدك`
      : `خدت ${data.amount} نقطة على نقاطك`;
  showSheet("win", "مبروك", msg);
}

async function loadStore() {
  const res = await api("/api/store");
  const data = await res.json();
  store = { items: data.items || [], points: data.points || 0, redemptions: data.redemptions || [] };
  renderStore();
}

/* ---------------- اللفة ---------------- */
async function spin() {
  if (spinning || state.spins_left <= 0) return;
  spinning = true;
  $("spinBtn").disabled = true;
  playSound("tap");

  const res = await api("/api/spin", { method: "POST" });
  const result = await res.json();

  if (!result.ok) {
    spinning = false;
    const m = result.message || { title: "مش دلوقتي", text: result.error || "" };
    if (result.need_setup || result.gate) {
      await refresh();
      renderGate();
      return;
    }
    showSheet("nothing", m.title, m.text);
    render();
    return;
  }

  const target = -((result.index * segAngle + segAngle / 2) % 360);
  const current = rotation % 360;
  const delta = (target - current + 360) % 360;
  rotation += SPIN_TURNS * 360 + delta;

  const rotor = $("rotor");
  rotor.style.transition = `transform ${SPIN_MS}ms cubic-bezier(.12,.72,.05,1)`;
  rotor.style.transform = `rotate(${rotation}deg)`;
  playSound("spin");

  setTimeout(async () => {
    spinning = false;
    state.balance = result.balance;
    state.points = result.points;
    state.spins_left = result.spins_left;
    const nothing = result.kind === "nothing";
    const icon = nothing ? "nothing" : result.kind === "double" ? "double" : "win";
    const msg = result.message || { title: "مبروك", text: `طلع لك: ${result.prize}` };
    showSheet(icon, msg.title, msg.text);
    await refresh();
  }, SPIN_MS + 120);
}

async function refresh() {
  const res = await api("/api/state");
  const data = await res.json();
  state = { ...state, ...data };
  render();
}

/* ---------------- ورقة النتيجة ---------------- */
const ICONS = {
  win: '<svg viewBox="0 0 24 24" fill="none" stroke="#f5c75a" stroke-width="1.7" stroke-linejoin="round"><path d="M12 3.5l2.4 4.9 5.4.8-3.9 3.8.9 5.4-4.8-2.6-4.8 2.6.9-5.4L4.2 9.2l5.4-.8z" fill="rgba(245,199,90,.25)"/></svg>',
  double: '<svg viewBox="0 0 24 24" fill="none" stroke="#f5c75a" stroke-width="1.6" stroke-linejoin="round"><path d="M9.5 3.8l1.7 3.5 3.8.6-2.8 2.7.7 3.8-3.4-1.8-3.4 1.8.7-3.8L4 7.9l3.8-.6z"/><path d="M16.6 12.4l1.1 2.3 2.5.4-1.8 1.8.4 2.5-2.2-1.2-2.2 1.2.4-2.5-1.8-1.8 2.5-.4z" opacity=".75"/></svg>',
  nothing: '<svg viewBox="0 0 24 24" fill="none" stroke="#f5c75a" stroke-width="1.7" stroke-linecap="round"><circle cx="12" cy="12" r="8.4"/><path d="M9.2 10.2h.01M14.8 10.2h.01" stroke-width="2.4"/><path d="M9.3 15.4h5.4"/></svg>',
};

function showSheet(kind, title, text) {
  $("sheetIcon").innerHTML = ICONS[kind] || ICONS.win;
  $("sheetTitle").textContent = title;
  $("sheetText").textContent = text;
  $("sheet").classList.add("is-open");
  $("sheetBackdrop").classList.add("is-open");
}
function hideSheet() {
  $("sheet").classList.remove("is-open");
  $("sheetBackdrop").classList.remove("is-open");
  if (sheetIsInviteWin) {
    sheetIsInviteWin = false;
    // بنسيب البار مكمّل شوية بعد ما يقفل الرسالة، عشان يشوف ٣ من ٣
    // قبل ما العداد يرجع صفر
    setTimeout(ackInviteWin, 1400);
  }
}

/* ---------------- التنقل ---------------- */
function go(view) {
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("is-active"));
  const el = document.getElementById("view-" + view);
  if (el) el.classList.add("is-active");
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("is-on", t.dataset.view === view));
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (view === "store") loadStore().catch(() => {});
}

/* ---------------- السحب والمهام والدعوات ---------------- */
async function submitWithdraw(e) {
  e.preventDefault();
  const amount = parseFloat($("amount").value || "0");
  const msg = $("withdrawMsg");
  msg.className = "form-msg";

  const res = await api("/api/withdraw", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ amount, method, phone: $("walletPhone").value.trim() }),
  });
  const data = await res.json();

  if (!data.ok) {
    const m = data.message || { text: data.error };
    msg.textContent = m.text || data.error;
    msg.classList.add("err");
    if (data.need_join) showSheet("nothing", m.title, m.text);
    return;
  }
  msg.textContent = data.message;
  msg.classList.add("ok");
  $("amount").value = "";
  state.balance = data.balance;
  render();
  refresh();
}

async function redeem(itemId) {
  const res = await api("/api/store/redeem", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ item_id: parseInt(itemId, 10) }),
  });
  const data = await res.json();
  if (!data.ok) {
    const m = data.message || { title: "مش دلوقتي", text: data.error };
    showSheet("nothing", m.title, m.text);
    return;
  }
  state.points = data.points;
  const m = data.message || { title: "تم", text: "تم الاستبدال" };
  showSheet(data.code ? "win" : "win", m.title, m.text);
  await refresh();
  await loadStore();
}

async function doTask(id) {
  const res = await api(`/api/task/${id}`, { method: "POST" });
  const data = await res.json();
  if (data.ok) await refresh();
  else showSheet("nothing", "خلاص", data.error);
}

async function invite() {
  try {
    const res = await api("/api/invite/link");
    const data = await res.json();
    const link = data.link || state.invite_link || "";
    if (!link) {
      showSheet("nothing", "مش متاح دلوقتي", "جرّب تاني بعد شوية.");
      return;
    }
    const text = `عجلة عجلة الحظ 🎡 العب واكسب جنيه ونقاط من غير ما تدفع حاجة`;
    const share = `https://t.me/share/url?url=${encodeURIComponent(link)}&text=${encodeURIComponent(text)}`;
    window.open(share, "_blank");
    showSheet("win", "لينك الدعوة", "ابعت اللينك لأصحابك. كل ما حد يدخل منه، الدعوة بتتحسبلك لوحدها.");
  } catch (e) {
    showSheet("nothing", "مش دلوقتي", "جرّب تاني بعد شوية.");
  }
}

/* ---------------- التشغيل ---------------- */
document.addEventListener("DOMContentLoaded", async () => {
  try {
    await loadState();
  } catch (e) {
    return;
  }

  $("spinBtn").addEventListener("click", spin);
  $("sheetClose").addEventListener("click", hideSheet);
  $("sheetBackdrop").addEventListener("click", hideSheet);
  $("withdrawForm").addEventListener("submit", submitWithdraw);
  $("inviteBtn").addEventListener("click", invite);
  const goBtn = $("startGo");
  if (goBtn) goBtn.addEventListener("click", () => { startDone = true; renderStart(); playSound("tap"); });
  $("gateContinue").addEventListener("click", verifyGate);
  gateRecheckOnReturn();

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => go(t.dataset.view)));
  // لينك من البوت بيقدر يفتح على شاشة معيّنة: /?view=wallet
  const wanted = new URLSearchParams(location.search).get("view");
  if (wanted && document.getElementById("view-" + wanted)) go(wanted);
  document.querySelectorAll("#methodChips .chip").forEach((chip) =>
    chip.addEventListener("click", () => {
      document.querySelectorAll("#methodChips .chip").forEach((c) => c.classList.remove("is-on"));
      chip.classList.add("is-on");
      method = chip.dataset.method;
    })
  );

  const params = new URLSearchParams(location.search);
  if (params.get("view")) go(params.get("view"));
  if (params.get("spin") === "1") setTimeout(spin, 400);
});
