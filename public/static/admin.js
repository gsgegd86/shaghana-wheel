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
  const s = config.settings;
  $("invitesPerSpin").value = s.invites_per_spin;
  $("minWithdraw").value = s.min_withdraw;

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
    ? pl.map((p) => `<li>
        <div>
          <span class="t-title">${p.name}</span>
          <span class="t-meta">${p.id}</span>
        </div>
        <span class="t-reward">${p.balance.toFixed(2)} جنيه · ${p.spins_left} لفة</span>
      </li>`).join("")
    : `<li><span class="t-meta">مفيش لاعبين لسه</span></li>`;

  $("eventsList").innerHTML = (config.admin_events || []).length
    ? config.admin_events.map((e) => `<li>
        <span class="${e.allowed ? "ok" : "no"}">${e.allowed ? "مسموح" : "مرفوض"}</span>
        <span>${e.name} · ${e.id} · ${e.at}</span>
      </li>`).join("")
    : `<li><span class="t-meta">مفيش محاولات</span></li>`;

  $("segmentList").innerHTML = config.segments
    .map(
      (seg, i) => `<li class="seg-row">
        <div class="seg-top">
          <input type="text" value="${seg.label}" data-label="${i}" aria-label="اسم الجايزة" />
          <span class="pct" data-pct="${i}">${seg.percent}%</span>
        </div>
        <div class="seg-bottom">
          <label>القيمة (${seg.kind_text})
            <input type="number" min="0" step="1" value="${seg.value}" data-value="${i}" inputmode="numeric" />
          </label>
          <label>الوزن
            <input type="number" min="0" step="1" value="${seg.weight}" data-weight="${i}" inputmode="numeric" />
          </label>
        </div>
      </li>`
    )
    .join("");
  document.querySelectorAll("[data-weight]").forEach((inp) => inp.addEventListener("input", recalcPercents));
  recalcPercents();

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

  tasks.querySelectorAll("[data-del]").forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/admin/tasks/${b.dataset.del}`, { method: "DELETE" });
      await load();
    })
  );
}

function recalcPercents() {
  const inputs = [...document.querySelectorAll("[data-weight]")];
  const total = inputs.reduce((sum, i) => sum + Math.max(0, parseFloat(i.value) || 0), 0) || 1;
  inputs.forEach((inp) => {
    const pct = (Math.max(0, parseFloat(inp.value) || 0) / total) * 100;
    document.querySelector(`[data-pct="${inp.dataset.weight}"]`).textContent = `${pct.toFixed(1)}%`;
  });
  $("weightTotal").textContent = "100%";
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

/* ---------------- الجوايز ---------------- */
$("segmentsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = $("segmentsMsg");
  const segs = [...document.querySelectorAll("[data-label]")].map((labelInput, i) => ({
    label: labelInput.value,
    value: parseFloat(document.querySelector(`[data-value="${i}"]`).value) || 0,
    weight: parseFloat(document.querySelector(`[data-weight="${i}"]`).value) || 0,
  }));
  try {
    await api("/api/admin/segments", { method: "POST", body: JSON.stringify({ segments: segs }) });
    msg.className = "form-msg ok";
    msg.textContent = "الجوايز اتحدثت — العجلة هتستخدمها من أول لفة ✅";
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
  await api("/api/admin/reset", { method: "POST" });
  await load();
});
