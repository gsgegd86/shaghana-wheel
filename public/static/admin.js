/* لوحة الإدارة — كل الطلبات بتروح للسيرفر ومعاها كلمة السر في الهيدر */

const $ = (id) => document.getElementById(id);
const TG = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (TG) { TG.ready(); TG.expand(); try { TG.setHeaderColor("#0b0a10"); } catch (e) {} }
const INIT_DATA = TG && TG.initData ? TG.initData : "";
let KEY = null;
let config = null;
let newType = "subscribe";
let newReward = "spin";

const TYPE_TEXT = { subscribe: "اشتراك", download: "تحميل", interact: "تفاعل" };
const REWARD_TEXT = { spin: "لفة", money: "فلوس", points: "نقاط" };
const MSG_LABEL = {
  win: "مكسب فلوس",
  points: "مكسب نقاط",
  double: "دبل (زيادة نقاط)",
  nothing: "حظ أوفر",
  invite: "خدت لفة من الدعوات",
  no_spins: "خلصت اللفات",
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Admin-Key": KEY || "",
      "X-Telegram-Init-Data": INIT_DATA,
      ...(options.headers || {}),
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "مشكلة في الطلب");
  return data;
}

/* ---------------- عرض البيانات ---------------- */
function render() {
  const alert = $("stateAlert");
  if (alert) {
    const blocked = !!config.state_error;
    alert.hidden = !blocked;
    if (blocked) {
      $("stateAlertMsg").textContent = config.state_error;
      // الأرقام اللي تحت دي افتراضيات مش بياناته، فبنخفيها
      $("panelView").classList.add("state-blocked");
    } else {
      $("panelView").classList.remove("state-blocked");
    }
  }
  const s = config.settings;
  $("invitesPerSpin").value = s.invites_per_spin;
  $("minWithdraw").value = s.min_withdraw;
  $("doubleMaxBonus").value = s.double_max_bonus != null ? s.double_max_bonus : 100;
  $("soundTap").checked = s.sound_tap !== false;
  $("soundSpin").checked = s.sound_spin !== false;
  $("welcomeText").value = s.welcome_text || "";
  $("actionsLive").checked = !!s.action_buttons_live;
  $("actionsLiveHint").textContent = s.action_buttons_live
    ? "شغالة: الأزرار ظاهرة للاعبين والمكافآت بتتصرف حسب حد كل زرار."
    : "مقفولة: الأزرار مش بتظهر ومفيش أي مكافأة بتتصرف.";
  const bot = config.bot || {};
  $("botUser").textContent = bot.username ? "@" + bot.username : "—";
  $("botWebhook").textContent = bot.webhook ? "متسجل ✅" : "مش متسجل";
  $("botInvites").textContent = bot.invite_seen != null ? bot.invite_seen : 0;

  const me = config.me || {};
  $("meName").textContent = me.name || "—";
  $("meId").textContent = me.id ? `ID: ${me.id}` : "";

  const pl = config.players || [];
  const totalBalance = pl.reduce((sum, p) => sum + p.balance, 0);
  $("stBalance").textContent = totalBalance.toFixed(2);
  $("stPoints").textContent = pl.reduce((sum, p) => sum + p.points, 0);
  $("stSpins").textContent = pl.reduce((sum, p) => sum + p.spins_left, 0);
  $("stInvites").textContent = pl.reduce((sum, p) => sum + p.invites, 0);

  $("playersList").innerHTML = pl.length
    ? pl.map((p) => `<li class="p-row">
        <div class="p-top">
          <div>
            <span class="t-title">${p.name}</span>
            <span class="t-meta">${p.id}</span>
          </div>
          <span class="t-reward">${p.balance.toFixed(2)} جنيه · ${p.points} نقطة · ${p.spins_left} لفة</span>
        </div>
        <div class="p-adjust">
          <input type="number" step="0.25" placeholder="جنيه" data-adj-money="${p.id}" inputmode="decimal" />
          <input type="number" step="1" placeholder="نقاط" data-adj-points="${p.id}" inputmode="numeric" />
          <input type="number" step="1" placeholder="لفات" data-adj-spins="${p.id}" inputmode="numeric" />
          <button type="button" class="mini-btn" data-adj-add="${p.id}">زوّد</button>
          <button type="button" class="mini-btn no" data-adj-sub="${p.id}">خصم</button>
        </div>
        <div class="p-ban">
          ${
            p.banned
              ? `<span class="ban-badge">موقوف</span>
                 <span class="ban-why">${p.ban_reason || ""}</span>
                 <button type="button" class="mini-btn" data-unban="${p.id}">فك الإيقاف</button>`
              : `<input type="text" placeholder="سبب الإيقاف (مطلوب)" data-ban-reason="${p.id}" />
                 <button type="button" class="mini-btn no" data-ban="${p.id}">إيقاف</button>`
          }
        </div>
      </li>`).join("")
    : `<li><span class="t-meta">مفيش لاعبين لسه</span></li>`;

  $("playersList").querySelectorAll("[data-adj-add],[data-adj-sub]").forEach((b) =>
    b.addEventListener("click", () => adjustPlayer(b.dataset.adjAdd || b.dataset.adjSub, b.hasAttribute("data-adj-add")))
  );
  $("playersList").querySelectorAll("[data-ban]").forEach((b) =>
    b.addEventListener("click", () => banPlayer(b.dataset.ban))
  );
  $("playersList").querySelectorAll("[data-unban]").forEach((b) =>
    b.addEventListener("click", () => unbanPlayer(b.dataset.unban))
  );

  const themes = config.themes || [];
  const grid = $("themeGrid");
  if (grid) {
    grid.innerHTML = themes
      .map((t) => `<button type="button" class="theme-card${t.name === (config.theme || "gold") ? " is-on" : ""}" data-theme="${t.name}">
        <span class="theme-preview" style="background:${t.bg};border-color:${t.accent}">
          <i style="background:${t.accent}"></i>
          <i style="background:${t.card}"></i>
          <i style="background:${t.accent2}"></i>
        </span>
        <span class="theme-name">${t.label}</span>
      </button>`)
      .join("");
    grid.querySelectorAll("[data-theme]").forEach((b) =>
      b.addEventListener("click", () => applyTheme(b.dataset.theme))
    );
  }

  const log = config.adjust_log || [];
  const logEl = $("adjustLog");
  if (logEl) {
    logEl.innerHTML = log.length
      ? log.map((e) => {
          const bits = [];
          if (e.kind === "ban") bits.push("إيقاف");
          else if (e.kind === "unban") bits.push("فك إيقاف");
          if (e.money) bits.push(`${e.money > 0 ? "+" : ""}${e.money.toFixed(2)} جنيه`);
          if (e.points) bits.push(`${e.points > 0 ? "+" : ""}${e.points} نقطة`);
          if (e.spins) bits.push(`${e.spins > 0 ? "+" : ""}${e.spins} لفة`);
          return `<li class="adj-row">
            <span class="adj-who">${e.player_name || e.player}</span>
            <span class="adj-what ${(e.money + e.points + (e.spins || 0)) >= 0 ? "ok" : "no"}">${bits.join(" · ")}</span>
            <span class="adj-before">${e.kind === "ban" || e.kind === "unban" ? (e.note || "") : `كان ${Number(e.before_balance).toFixed(2)} / ${e.before_points}${e.before_spins != null ? " / " + e.before_spins + " لفة" : ""}`}</span>
            <span class="adj-at">${e.at}</span>
          </li>`;
        }).join("")
      : `<li><span class="t-meta">مفيش تعديلات لسه</span></li>`;
  }

  $("eventsList").innerHTML = (config.admin_events || []).length
    ? config.admin_events.map((e) => `<li>
        <span class="${e.allowed ? "ok" : "no"}">${e.allowed ? "مسموح" : "مرفوض"}</span>
        <span>${e.name} · ${e.id} · ${e.at}</span>
      </li>`).join("")
    : `<li><span class="t-meta">مفيش محاولات</span></li>`;

  PALETTE = config.segment_palette || [];
  segDraft = (config.segments || []).map((x, i) => ({
    label: x.label,
    kind: x.kind,
    value: x.value,
    weight: x.weight,
    color: x.color || (PALETTE[i] && PALETTE[i].hex) || "#1F9D5A",
  }));
  renderSegDraft();

  $("messageList").innerHTML = (config.message_kinds || [])
    .map((kind) => {
      const m = config.messages[kind] || { title: "", text: "" };
      return `<div class="msg-row">
        <span class="msg-kind">${MSG_LABEL[kind] || kind}</span>
        <input type="text" value="${m.title}" data-msg-title="${kind}" placeholder="العنوان" />
        <input type="text" value="${m.text}" data-msg-text="${kind}" placeholder="النص — استخدم {prize}" />
      </div>`;
    })
    .join("");

  const tasks = $("adminTasks");
  tasks.innerHTML = config.tasks.length
    ? config.tasks
        .map(
          (t) => `<li>
            <div>
              <span class="t-title">${t.title}</span>
              <span class="t-meta">${TYPE_TEXT[t.type] || t.type} · مكافأة: <span class="t-reward">${t.reward_value} ${REWARD_TEXT[t.reward_kind]}</span></span>
            </div>
            <button type="button" class="del-btn" data-del="${t.id}">حذف</button>
          </li>`
        )
        .join("")
    : `<li><span class="t-meta">مفيش مهام — ضيف واحدة من تحت</span></li>`;

  const chans = config.channels || [];
  $("channelGate").checked = !!(config.channel_gate && config.channel_gate.enabled);
  const chList = $("channelsList");
  chList.innerHTML = chans.length
    ? chans
        .map((c) => {
          const verified = (c.kind || "verified") !== "open";
          const st = c.check || {};
          const warn =
            st.state === "no_rights" || st.state === "not_found"
              ? `<span class="ch-warn">${st.text}</span>`
              : "";
          return `<li>
            <div>
              <span class="t-title">${c.title || c.chat}</span>
              <span class="t-meta">${c.chat} · <b class="${verified ? "k-verified" : "k-open"}">${verified ? "موثّقة" : "مفتوحة"}</b></span>
              ${warn}
            </div>
            <button type="button" class="del-btn" data-delch="${c.id}">حذف</button>
          </li>`;
        })
        .join("")
    : `<li><span class="t-meta">مفيش قنوات — ضيف واحدة من تحت</span></li>`;

  chList.querySelectorAll("[data-delch]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("حذف القناة دي من قنوات الاشتراك؟")) return;
      await api(`/api/admin/channels/${b.dataset.delch}`, { method: "DELETE" });
      await load();
    })
  );

  tasks.querySelectorAll("[data-del]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("حذف المهمة دي؟")) return;
      await api(`/api/admin/tasks/${b.dataset.del}`, { method: "DELETE" });
      await load();
    })
  );

  renderProofs();
  renderActionButtons();
  renderExtras();
}

/* ---------------- إثباتات المهام ---------------- */
const PROOF_STATUS = { pending: "مستني المراجعة", approved: "مقبول", rejected: "مرفوض", reopened: "اتفتح تاني" };

function renderProofs() {
  const list = $("proofsList");
  if (!list) return;
  const rows = (config.proofs || []).slice().reverse();
  list.innerHTML = rows.length
    ? rows
        .map(
          (p) => `<li class="stacked">
            <div class="stack-head">
              <span class="t-title">${p.task_title}</span>
              <span class="status st-${p.status}">${PROOF_STATUS[p.status] || p.status}</span>
            </div>
            <span class="t-meta">${p.user_name || p.user_id} · <span dir="ltr">${p.at}</span> · محاولة ${p.attempts}</span>
            ${p.image_url ? `<img class="proof-img" src="${p.image_url}" alt="إثبات" loading="lazy" />` : ""}
            ${p.reason ? `<span class="t-meta">السبب: ${p.reason}</span>` : ""}
            ${p.status === "pending"
              ? `<input class="reason-input" id="preason-${p.id}" type="text" placeholder="سبب الرفض (لو هترفض)" />
                 <div class="row-actions">
                   <button type="button" class="mini-btn ok" data-pact="approve" data-pid="${p.id}">موافقة</button>
                   <button type="button" class="mini-btn no" data-pact="reject" data-pid="${p.id}">رفض</button>
                 </div>`
              : `<div class="row-actions">
                   <button type="button" class="mini-btn" data-preopen="${p.id}">افتح محاولة</button>
                 </div>`}
          </li>`
        )
        .join("")
    : `<li><span class="t-meta">مفيش إثباتات</span></li>`;

  list.querySelectorAll("[data-pact]").forEach((b) =>
    b.addEventListener("click", async () => {
      const msg = $("proofsMsg");
      const act = b.dataset.pact;
      const reasonEl = document.getElementById("preason-" + b.dataset.pid);
      const reason = reasonEl ? reasonEl.value.trim() : "";
      if (act === "reject" && !reason) {
        msg.className = "form-msg err";
        msg.textContent = "اكتب سبب الرفض — اللاعب هيشوفه.";
        return;
      }
      if (act === "approve" && !confirm("قبول الإثبات هيصرف المكافأة للاعب. تمام؟")) return;
      try {
        await api(`/api/admin/proofs/${b.dataset.pid}/decision`, {
          method: "POST",
          body: JSON.stringify({ action: act, reason }),
        });
        msg.className = "form-msg ok";
        msg.textContent = "اتسجل القرار ✅";
        await load();
      } catch (err) {
        msg.className = "form-msg err";
        msg.textContent = err.message;
      }
    })
  );
  list.querySelectorAll("[data-preopen]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/admin/proofs/${b.dataset.preopen}/reopen`, { method: "POST", body: "{}" });
      await load();
    })
  );
}

/* ---------------- أزرار المكافآت ---------------- */
const LIMIT_TEXT = { daily: "كل يوم", once: "مرة واحدة", none: "من غير حد" };

function renderActionButtons() {
  const list = $("actionList");
  if (!list) return;
  const btns = config.action_buttons || [];
  list.innerHTML = btns.length
    ? btns
        .map(
          (b) => `<li>
            <div>
              <span class="t-title"><span class="color-dot" style="background:${b.color}"></span>${b.label}</span>
              <span class="t-meta">${b.kind === "cash" ? `${b.amount} جنيه` : `${b.amount} نقطة`} · ${LIMIT_TEXT[b.limit_mode] || b.limit_mode}${b.limit_mode === "daily" ? ` (${b.limit_count})` : ""} · ${b.visible ? "ظاهر" : "مخفي"}</span>
            </div>
            <div class="row-actions">
              <button type="button" class="mini-btn" data-atoggle="${b.id}" data-vis="${b.visible ? "0" : "1"}">${b.visible ? "إخفاء" : "إظهار"}</button>
              <button type="button" class="mini-btn no" data-adel="${b.id}">حذف</button>
            </div>
          </li>`
        )
        .join("")
    : `<li><span class="t-meta">مفيش أزرار — ضيف واحد من تحت</span></li>`;

  list.querySelectorAll("[data-adel]").forEach((el) =>
    el.addEventListener("click", async () => {
      if (!confirm("حذف الزرار ده نهائي؟")) return;
      await api("/api/admin/action-buttons/delete", {
        method: "POST",
        body: JSON.stringify({ id: Number(el.dataset.adel) }),
      });
      await load();
    })
  );
  list.querySelectorAll("[data-atoggle]").forEach((el) =>
    el.addEventListener("click", async () => {
      const btn = (config.action_buttons || []).find((x) => String(x.id) === el.dataset.atoggle);
      if (!btn) return;
      await api("/api/admin/action-buttons/update", {
        method: "POST",
        body: JSON.stringify({ ...btn, visible: el.dataset.vis === "1" }),
      });
      await load();
    })
  );
}

/* ---------------- محرر قطاعات العجلة ---------------- */
let segDraft = [];
const SEG_KINDS = [
  ["cash", "فلوس (جنيه)"],
  ["spin", "لفة إضافية"],
  ["points", "نقاط"],
  ["nothing", "حظ أوفر"],
  ["double", "دبل نقاط (٪)"],
];

var PALETTE = [];

function segSwatches(i, current) {
  return PALETTE.map(
    (c) => `<button type="button" class="swatch${c.hex.toUpperCase() === String(current).toUpperCase() ? " on" : ""}"
      style="--sw:${c.hex}" data-scolor="${i}" data-hex="${c.hex}" title="${c.name}" aria-label="${c.name}"></button>`
  ).join("");
}

function renderSegDraft() {
  const list = $("segmentList");
  if (!list) return;
  list.innerHTML = segDraft
    .map(
      (seg, i) => `<li class="seg-row">
        <div class="seg-top">
          <span class="seg-dot" style="--sw:${seg.color}"></span>
          <input type="text" value="${seg.label}" data-slabel="${i}" aria-label="اسم الجايزة" />
          <span class="pct" data-pct="${i}">0%</span>
          <button type="button" class="mini-btn no" data-sdel="${i}" aria-label="حذف القطاع">حذف</button>
        </div>
        <div class="seg-colors">
          <span class="seg-colors-label">اللون</span>
          <div class="swatch-row">${segSwatches(i, seg.color)}
            <label class="swatch custom" style="--sw:${seg.color}" title="لون تاني">
              <input type="color" value="${seg.color}" data-shex="${i}" aria-label="لون مخصص" />
            </label>
          </div>
        </div>
        <div class="seg-bottom">
          <label>النوع
            <select data-skind="${i}">
              ${SEG_KINDS.map(([v, t]) => `<option value="${v}" ${seg.kind === v ? "selected" : ""}>${t}</option>`).join("")}
            </select>
          </label>
          <label>القيمة
            <input type="number" min="0" step="1" value="${seg.value}" data-svalue="${i}" inputmode="numeric" />
          </label>
          <label>الوزن
            <input type="number" min="0" step="0.01" value="${seg.weight}" data-sweight="${i}" inputmode="decimal" />
          </label>
        </div>
      </li>`
    )
    .join("");

  list.querySelectorAll("[data-scolor]").forEach((el) =>
    el.addEventListener("click", () => {
      segDraft[+el.dataset.scolor].color = el.dataset.hex;
      renderSegDraft();
      recalcPercents();
    })
  );
  list.querySelectorAll("[data-shex]").forEach((el) =>
    el.addEventListener("input", () => {
      segDraft[+el.dataset.shex].color = el.value;
      const dot = el.closest(".seg-row") && el.closest(".seg-row").querySelector(".seg-dot");
      if (dot) dot.style.setProperty("--sw", el.value);
    })
  );
  list.querySelectorAll("[data-slabel]").forEach((el) =>
    el.addEventListener("input", () => (segDraft[+el.dataset.slabel].label = el.value))
  );
  list.querySelectorAll("[data-skind]").forEach((el) =>
    el.addEventListener("change", () => (segDraft[+el.dataset.skind].kind = el.value))
  );
  list.querySelectorAll("[data-svalue]").forEach((el) =>
    el.addEventListener("input", () => {
      segDraft[+el.dataset.svalue].value = parseFloat(el.value) || 0;
      recalcPercents();
    })
  );
  list.querySelectorAll("[data-sweight]").forEach((el) =>
    el.addEventListener("input", () => {
      segDraft[+el.dataset.sweight].weight = parseFloat(el.value) || 0;
      recalcPercents();
    })
  );
  list.querySelectorAll("[data-sdel]").forEach((el) =>
    el.addEventListener("click", () => {
      if (segDraft.length <= 2) {
        alert("لازم يكون فيه قطاعين على الأقل");
        return;
      }
      if (!confirm("حذف القطاع ده من العجلة؟")) return;
      segDraft.splice(+el.dataset.sdel, 1);
      renderSegDraft();
    })
  );
  recalcPercents();
}

$("addSegmentBtn").addEventListener("click", () => {
  if (segDraft.length >= 16) {
    alert("أقصى عدد قطاعات 16");
    return;
  }
  segDraft.push({ label: "جايزة جديدة", kind: "cash", value: 5, weight: 1 });
  renderSegDraft();
});

function recalcPercents() {
  const total = segDraft.reduce((sum, x) => sum + Math.max(0, x.weight || 0), 0) || 1;
  document.querySelectorAll("[data-pct]").forEach((el, i) => {
    const seg = segDraft[i];
    if (!seg) return;
    el.textContent = `${((Math.max(0, seg.weight || 0) / total) * 100).toFixed(1)}%`;
  });
  const totalEl = $("weightTotal");
  if (totalEl) totalEl.textContent = `${segDraft.reduce((a, x) => a + Math.max(0, x.weight || 0), 0).toFixed(2)}`;
}

async function load() {
  config = await api("/api/admin/config");
  render();
}

/* ---------------- الدخول ---------------- */
if (INIT_DATA) {
  $("loginView").classList.remove("is-active");
  $("panelView").classList.add("is-active");
  load().catch((err) => {
    $("panelView").classList.remove("is-active");
    $("loginView").classList.add("is-active");
    $("loginMsg").textContent = err.message;
  });
}

/* ---------------- تابات اللوحة ---------------- */
function showTab(name) {
  document.querySelectorAll(".admin-section").forEach((sec) => {
    sec.classList.toggle("is-on", sec.id === "tab-" + name);
  });
  document.querySelectorAll(".admin-tab").forEach((t) => {
    t.classList.toggle("is-on", t.dataset.tab === name);
  });
  try {
    localStorage.setItem("shaghana-admin-tab", name);
  } catch (e) {
    /* مش مشكلة */
  }
  window.scrollTo({ top: 0, behavior: "smooth" });
}

document.querySelectorAll(".admin-tab").forEach((t) =>
  t.addEventListener("click", () => showTab(t.dataset.tab))
);

try {
  const saved = localStorage.getItem("shaghana-admin-tab");
  if (saved && document.getElementById("tab-" + saved)) showTab(saved);
} catch (e) {
  /* مش مشكلة */
}

/* ---------------- أزرار المكافآت: إضافة ---------------- */
let actionKind = "points";
let actionLimit = "daily";
document.querySelectorAll("#actionKindChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    actionKind = c.dataset.akind;
    document.querySelectorAll("#actionKindChips .chip").forEach((x) => x.classList.toggle("is-on", x === c));
  })
);
document.querySelectorAll("#actionLimitChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    actionLimit = c.dataset.alimit;
    document.querySelectorAll("#actionLimitChips .chip").forEach((x) => x.classList.toggle("is-on", x === c));
  })
);

$("actionForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("actionMsg");
  try {
    await api("/api/admin/action-buttons", {
      method: "POST",
      body: JSON.stringify({
        label: $("actionLabel").value.trim(),
        kind: actionKind,
        amount: parseFloat($("actionAmount").value) || 0,
        color: $("actionColor").value,
        order: parseInt($("actionOrder").value, 10) || 0,
        visible: true,
        limit_mode: actionLimit,
        limit_count: parseInt($("actionLimitCount").value, 10) || 1,
      }),
    });
    $("actionLabel").value = "";
    msg.className = "form-msg ok";
    msg.textContent = "اتضاف الزرار ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

/* ---------------- مفتاح تشغيل الأزرار ---------------- */
$("actionsLive").addEventListener("change", async () => {
  const s = config.settings;
  try {
    await api("/api/admin/settings", {
      method: "POST",
      body: JSON.stringify({
        invites_per_spin: s.invites_per_spin,
        min_withdraw: s.min_withdraw,
        double_max_bonus: s.double_max_bonus,
        sound_tap: s.sound_tap !== false,
        sound_spin: s.sound_spin !== false,
        welcome_text: s.welcome_text || "",
        action_buttons_live: $("actionsLive").checked,
      }),
    });
    await load();
  } catch (err) {
    $("actionsLive").checked = !$("actionsLive").checked;
    alert(err.message);
  }
});

$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  KEY = $("password").value.trim();
  try {
    await load();
    $("loginView").classList.remove("is-active");
    $("panelView").classList.add("is-active");
    $("loginMsg").textContent = "";
  } catch (err) {
    KEY = null;
    $("loginMsg").textContent = err.message;
  }
});

/* ---------------- الإعدادات ---------------- */
$("settingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("settingsMsg");
  try {
    await api("/api/admin/settings", {
      method: "POST",
      body: JSON.stringify({
        invites_per_spin: parseInt($("invitesPerSpin").value, 10) || 1,
        min_withdraw: parseFloat($("minWithdraw").value) || 1,
        double_max_bonus: parseInt($("doubleMaxBonus").value, 10) || 100,
        sound_tap: $("soundTap").checked,
        sound_spin: $("soundSpin").checked,
        action_buttons_live: $("actionsLive").checked,
        welcome_text: $("welcomeText").value,
      }),
    });
    msg.className = "form-msg ok";
    msg.textContent = "اتحفظت ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

async function applyTheme(name) {
  const msg = $("themeMsg");
  try {
    await api("/api/admin/theme", { method: "POST", body: JSON.stringify({ name }) });
    if (msg) { msg.className = "form-msg ok"; msg.textContent = "الثيم اتغير ✓ — اللاعبين هيشوفوه أول ما يفتحوا"; }
    await load();
  } catch (err) {
    if (msg) { msg.className = "form-msg err"; msg.textContent = err.message; }
  }
}

async function banPlayer(pid) {
  const input = document.querySelector(`[data-ban-reason="${pid}"]`);
  const reason = (input && input.value || "").trim();
  const msg = $("adjustMsg");
  if (!reason) {
    if (msg) { msg.className = "form-msg err"; msg.textContent = "اكتب سبب الإيقاف الأول"; }
    return;
  }
  try {
    await api(`/api/admin/players/${pid}/ban`, { method: "POST", body: JSON.stringify({ reason }) });
    if (msg) { msg.className = "form-msg ok"; msg.textContent = "اللاعب اتوقف ✓"; }
    await load();
  } catch (err) {
    if (msg) { msg.className = "form-msg err"; msg.textContent = err.message; }
  }
}

async function unbanPlayer(pid) {
  const msg = $("adjustMsg");
  try {
    await api(`/api/admin/players/${pid}/unban`, { method: "POST", body: "{}" });
    if (msg) { msg.className = "form-msg ok"; msg.textContent = "اتفك الإيقاف ✓"; }
    await load();
  } catch (err) {
    if (msg) { msg.className = "form-msg err"; msg.textContent = err.message; }
  }
}

async function adjustPlayer(pid, add) {
  const moneyEl = document.querySelector(`[data-adj-money="${pid}"]`);
  const pointsEl = document.querySelector(`[data-adj-points="${pid}"]`);
  const spinsEl = document.querySelector(`[data-adj-spins="${pid}"]`);
  const sign = add ? 1 : -1;
  const money = sign * (parseFloat(moneyEl && moneyEl.value) || 0);
  const points = sign * (parseFloat(pointsEl && pointsEl.value) || 0);
  const spins = sign * (parseInt(spinsEl && spinsEl.value, 10) || 0);
  const msg = $("adjustMsg");
  try {
    await api(`/api/admin/players/${pid}/adjust`, {
      method: "POST",
      body: JSON.stringify({ money, points, spins }),
    });
    if (moneyEl) moneyEl.value = "";
    if (pointsEl) pointsEl.value = "";
    if (spinsEl) spinsEl.value = "";
    if (msg) { msg.className = "form-msg ok"; msg.textContent = add ? "اتزود ✓" : "اتخصم ✓"; }
    await load();
  } catch (err) {
    if (msg) { msg.className = "form-msg err"; msg.textContent = err.message; }
  }
}

/* ---------------- الجوايز ---------------- */
$("segmentsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("segmentsMsg");
  try {
    await api("/api/admin/segments", { method: "POST", body: JSON.stringify({ segments: segDraft }) });
    msg.className = "form-msg ok";
    msg.textContent = "العجلة اتحدثت ✅ — هتستخدم من أول لفة";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

/* ---------------- الرسائل ---------------- */
$("messagesForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("messagesMsg");
  const payload = { messages: {} };
  document.querySelectorAll("[data-msg-title]").forEach((inp) => {
    const kind = inp.dataset.msgTitle;
    payload.messages[kind] = {
      title: inp.value,
      text: document.querySelector(`[data-msg-text="${kind}"]`).value,
    };
  });
  try {
    await api("/api/admin/messages", { method: "POST", body: JSON.stringify(payload) });
    msg.className = "form-msg ok";
    msg.textContent = "الرسائل اتحفظت ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

/* ---------------- إضافة مهمة ---------------- */
document.querySelectorAll("#typeChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    document.querySelectorAll("#typeChips .chip").forEach((x) => x.classList.remove("is-on"));
    c.classList.add("is-on");
    newType = c.dataset.type;
  })
);
document.querySelectorAll("#rewardChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    document.querySelectorAll("#rewardChips .chip").forEach((x) => x.classList.remove("is-on"));
    c.classList.add("is-on");
    newReward = c.dataset.reward;
  })
);

$("channelGate").addEventListener("change", async (e) => {
  const msg = $("channelMsg");
  try {
    await api("/api/admin/channel-gate", {
      method: "POST",
      body: JSON.stringify({ enabled: e.target.checked }),
    });
    msg.className = "form-msg ok";
    msg.textContent = e.target.checked ? "شرط الاشتراك اتفعّل ✅" : "شرط الاشتراك اتقفل";
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
    await load();
  }
});

$("channelForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("channelMsg");
  try {
    await api("/api/admin/channels", {
      method: "POST",
      body: JSON.stringify({
        chat: $("channelChat").value,
        title: $("channelTitle").value,
      }),
    });
    $("channelChat").value = "";
    $("channelTitle").value = "";
    msg.className = "form-msg ok";
    msg.textContent = "القناة اتضافت ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

function syncTaskFields() {
  const isSub = newType === "subscribe";
  $("taskChannelField").hidden = !isSub;
  $("taskKindHint").textContent = isSub
    ? "مهمة الاشتراك بتتحقق من تليجرام نفسها: البوت لازم يكون أدمن في القناة."
    : newType === "proof"
      ? "السكرين: اللاعب بيبعت الصورة للبوت، وإنت بتراجعها هنا."
      : "المهمة دي بتتأكد من كلام اللاعب بس (تحميل/تفاعل) — مفيش تحقق آلي.";
}
document.querySelectorAll("#typeChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    newType = c.dataset.type;
    syncTaskFields();
  })
);
syncTaskFields();

$("taskForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("taskMsg");
  try {
    await api("/api/admin/tasks", {
      method: "POST",
      body: JSON.stringify({
        title: $("taskTitle").value,
        type: newType,
        reward_kind: newReward,
        reward_value: parseFloat($("taskValue").value) || 1,
        channel: $("taskChannel").value.trim(),
      }),
    });
    $("taskTitle").value = "";
    msg.className = "form-msg ok";
    msg.textContent = "المهمة اتضافت ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});

/* ---------------- إعادة الضبط ---------------- */
$("resetBtn").addEventListener("click", async () => {
  if (!confirm("ده هيرجّع أرصدة ولفات كل اللاعبين لأولها. متأكد؟")) return;
  await api("/api/admin/reset", { method: "POST" });
  await load();
});


/* ============================================================
   الجزء الجديد: طلبات السحب + المتجر
   ============================================================ */
const STATUS_TEXT = {
  pending: "مستني الموافقة",
  approved: "اتوافق عليه",
  paid: "اتدفع",
  delivered: "اتسلّم",
  rejected: "مرفوض",
};

function renderExtras() {
  /* ---- طلبات السحب ---- */
  const wl = $("withdrawalsList");
  const rows = config.withdrawals || [];
  wl.innerHTML = rows.length
    ? rows
        .map(
          (w) => `<li class="stacked">
            <div class="stack-head">
              <span class="t-title">${w.amount} جنيه · ${w.method}</span>
              <span class="status st-${w.status}">${STATUS_TEXT[w.status] || w.status}</span>
            </div>
            <span class="t-meta">${w.user_name || w.user_id} · <span dir="ltr">${w.phone || "—"}</span> · <span dir="ltr">${w.at}</span></span>
            ${w.status === "pending" ? `<input class="reason-input" id="reason-${w.id}" type="text" placeholder="سبب الرفض (لو هترفض)" />` : ""}
            <div class="row-actions">
              ${w.status === "pending" ? `<button type="button" class="mini-btn" data-wact="approve" data-wid="${w.id}">موافقة</button>` : ""}
              ${w.status !== "paid" && w.status !== "rejected" ? `<button type="button" class="mini-btn ok" data-wact="paid" data-wid="${w.id}">اتدفع</button>` : ""}
              ${w.status !== "paid" && w.status !== "rejected" ? `<button type="button" class="mini-btn no" data-wact="reject" data-wid="${w.id}">رفض</button>` : ""}
            </div>
          </li>`
        )
        .join("")
    : `<li><span class="t-meta">مفيش طلبات سحب</span></li>`;

  wl.querySelectorAll("[data-wact]").forEach((b) =>
    b.addEventListener("click", async () => {
      const msg = $("withdrawalsMsg");
      const act = b.dataset.wact;
      const reasonEl = document.getElementById("reason-" + b.dataset.wid);
      const reason = reasonEl ? reasonEl.value.trim() : "";
      if (act === "reject" && !reason) {
        msg.className = "form-msg err";
        msg.textContent = "اكتب سبب الرفض الأول — اللاعب هيشوفه في الرسالة.";
        return;
      }
      if (act === "paid" && !confirm("متأكد إنك دفعت المبلغ ده فعلًا بره التطبيق؟")) return;
      if (act === "reject" && !confirm("رفض الطلب هيرجّع المبلغ لرصيد اللاعب. تمام؟")) return;
      try {
        await api(`/api/admin/withdrawals/${b.dataset.wid}/decision`, {
          method: "POST",
          body: JSON.stringify({ action: act, reason }),
        });
        msg.className = "form-msg ok";
        msg.textContent = "اتسجل القرار ✅";
        await load();
      } catch (err) {
        msg.className = "form-msg err";
        msg.textContent = err.message;
      }
    })
  );

  /* ---- عناصر المتجر ---- */
  const il = $("itemsList");
  const items = config.store_items || [];
  il.innerHTML = items.length
    ? items
        .map((it) => {
          const left = it.codes_total ? `${it.codes_left} كود فاضل من ${it.codes_total}` : (it.stock >= 0 ? `مخزون ${it.stock}` : "مخزون مفتوح");
          return `<li>
            <div>
              <span class="t-title">${it.title} ${it.visible ? "" : "· مخفي"}</span>
              <span class="t-meta">${it.price} نقطة · ${it.kind === "code" ? "أكواد" : "يدوي"} · ${left}</span>
            </div>
            <div class="row-actions">
              <button type="button" class="mini-btn" data-toggle="${it.id}" data-vis="${it.visible ? "0" : "1"}">${it.visible ? "إخفاء" : "إظهار"}</button>
              <button type="button" class="mini-btn no" data-delitem="${it.id}">حذف</button>
            </div>
          </li>`;
        })
        .join("")
    : `<li><span class="t-meta">مفيش عناصر — ضيف واحد من تحت</span></li>`;

  il.querySelectorAll("[data-delitem]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("حذف العنصر نهائي؟ الأكواد اللي فيه بتتمسح معاه.")) return;
      await api(`/api/admin/store/items/${b.dataset.delitem}`, { method: "DELETE" });
      await load();
    })
  );
  il.querySelectorAll("[data-toggle]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/admin/store/items/${b.dataset.toggle}`, {
        method: "PATCH",
        body: JSON.stringify({ visible: b.dataset.vis === "1" }),
      });
      await load();
    })
  );

  /* ---- طلبات الاستبدال ---- */
  const rl = $("redemptionsList");
  const reds = config.redemptions || [];
  rl.innerHTML = reds.length
    ? reds
        .map(
          (r) => `<li>
            <div>
              <span class="t-title">${r.item_title} · ${r.points} نقطة</span>
              <span class="t-meta">${r.user_name || r.user_id} · <span dir="ltr">${r.at}</span> · <span class="status st-${r.status}">${STATUS_TEXT[r.status] || r.status}</span></span>
            </div>
            <div class="row-actions">
              ${r.status === "pending" ? `<button type="button" class="mini-btn" data-ract="approve" data-rid="${r.id}">موافقة</button>` : ""}
              ${r.status !== "delivered" && r.status !== "rejected" ? `<button type="button" class="mini-btn ok" data-ract="deliver" data-rid="${r.id}">اتسلّم</button>` : ""}
              ${r.status !== "delivered" && r.status !== "rejected" ? `<button type="button" class="mini-btn no" data-ract="reject" data-rid="${r.id}">رفض</button>` : ""}
            </div>
          </li>`
        )
        .join("")
    : `<li><span class="t-meta">مفيش طلبات استبدال</span></li>`;

  rl.querySelectorAll("[data-ract]").forEach((b) =>
    b.addEventListener("click", async () => {
      const msg = $("redemptionsMsg");
      try {
        await api(`/api/admin/store/redemptions/${b.dataset.rid}/decision`, {
          method: "POST",
          body: JSON.stringify({ action: b.dataset.ract }),
        });
        msg.className = "form-msg ok";
        msg.textContent = "اتسجل القرار ✅";
        await load();
      } catch (err) {
        msg.className = "form-msg err";
        msg.textContent = err.message;
      }
    })
  );
}

/* ---- نوع القناة الجديدة ---- */
let newChannelKind = "verified";
document.querySelectorAll("#channelKindChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    document.querySelectorAll("#channelKindChips .chip").forEach((x) => x.classList.remove("is-on"));
    c.classList.add("is-on");
    newChannelKind = c.dataset.kind;
  })
);

/* ---- نوع العنصر الجديد ---- */
let newItemKind = "manual";
let itemImageData = "";
document.querySelectorAll("#itemKindChips .chip").forEach((c) =>
  c.addEventListener("click", () => {
    document.querySelectorAll("#itemKindChips .chip").forEach((x) => x.classList.remove("is-on"));
    c.classList.add("is-on");
    newItemKind = c.dataset.ikind;
    $("codesField").hidden = newItemKind !== "code";
  })
);

/* ---- صورة العنصر: بتصغّر في المتصفح قبل ما تتخزن ---- */
$("itemImage").addEventListener("change", (e) => {
  const file = e.target.files && e.target.files[0];
  if (!file) { itemImageData = ""; return; }
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      const max = 700;
      const scale = Math.min(1, max / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      itemImageData = canvas.toDataURL("image/jpeg", 0.72);
    };
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
});

/* ---- المخزون: مفتوح ولا رقم ---- */
function syncStockField() {
  const unlimited = $("itemUnlimited").checked;
  $("itemStockField").hidden = unlimited;
}
$("itemUnlimited").addEventListener("change", syncStockField);
syncStockField();

/* ---- صورة العنصر: زرار عربي بدل زرار المتصفح الإنجليزي ---- */
$("itemImageBtn").addEventListener("click", () => $("itemImage").click());
$("itemImage").addEventListener("change", () => {
  const f = $("itemImage").files && $("itemImage").files[0];
  $("itemImageName").textContent = f ? f.name : "مفيش صورة مختارة";
  $("itemImageName").classList.toggle("has-file", !!f);
});

$("itemForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("itemMsg");
  try {
    await api("/api/admin/store/items", {
      method: "POST",
      body: JSON.stringify({
        title: $("itemTitle").value,
        desc: $("itemDesc").value,
        image: itemImageData,
        price: parseInt($("itemPrice").value, 10) || 100,
        kind: newItemKind,
        stock: $("itemUnlimited").checked ? -1 : (parseInt($("itemStock").value, 10) || 0),
        codes: $("itemCodes").value,
      }),
    });
    $("itemTitle").value = "";
    $("itemDesc").value = "";
    $("itemImage").value = "";
    $("itemImageName").textContent = "مفيش صورة مختارة";
    $("itemImageName").classList.remove("has-file");
    $("itemCodes").value = "";
    $("itemImage").value = "";
    itemImageData = "";
    msg.className = "form-msg ok";
    msg.textContent = "العنصر اتضاف ✅";
    await load();
  } catch (err) {
    msg.className = "form-msg err";
    msg.textContent = err.message;
  }
});
