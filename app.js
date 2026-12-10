/* عجلة شغلانة — منطق الصفحة
   - بيبني العجلة من القطاعات اللي جاية من السيرفر
   - بيلف بالحركة وبيوقف على القطاع اللي السيرفر اختاره
   - المهام والدعوات بتيجي من السيرفر (لوحة الإدارة هي اللي بتحددها)
*/

const SEG_ANGLE_STEP = 45;     // بيتحسب تاني من عدد القطاعات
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
  return res;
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
let state = { balance: 0, points: 0, spins_left: 0, invites: 0, invites_per_spin: 3, tasks: [], history: [] };
let segAngle = SEG_ANGLE_STEP;
let rotation = 0;
let spinning = false;
let method = "فودافون كاش";

/* ---------------- بناء العجلة ---------------- */
function polar(cx, cy, r, deg) {
  const rad = ((deg - 90) * Math.PI) / 180;
  return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
}

function buildWheel(labels) {
  const cx = 160, cy = 160, R = 150;
  const n = labels.length || 8;
  segAngle = 360 / n;
  const gold = ["#F3C25C", "#E3A63A"];
  let svg = "";

  labels.forEach((label, i) => {
    const a1 = i * segAngle;
    const a2 = a1 + segAngle;
    const [x1, y1] = polar(cx, cy, R, a1);
    const [x2, y2] = polar(cx, cy, R, a2);
    const isGold = i % 2 === 0;
    const fill = isGold ? gold[i % 2] : "#221D2B";
    svg += `<path d="M${cx} ${cy} L${x1.toFixed(2)} ${y1.toFixed(2)} A${R} ${R} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)} Z"
              fill="${fill}" stroke="rgba(11,10,16,.85)" stroke-width="1.5"/>`;

    let mid = a1 + segAngle / 2;
    const flip = mid > 95 && mid < 265 ? 180 : 0;
    svg += `<text x="${cx}" y="${cy - R * 0.66}" transform="rotate(${mid} ${cx} ${cy}) rotate(${flip} ${cx} ${cy - R * 0.66})"
              text-anchor="middle" dominant-baseline="middle"
              font-family="Cairo, system-ui, sans-serif" font-size="13" font-weight="800"
              fill="${isGold ? "#2a1d02" : "#efe7d8"}">${label}</text>`;
  });

  svg += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="none" stroke="rgba(245,199,90,.55)" stroke-width="4"/>`;
  svg += `<circle cx="${cx}" cy="${cy}" r="${R - 8}" fill="none" stroke="rgba(255,255,255,.07)" stroke-width="1"/>`;
  $("wheel").innerHTML = svg;
}

/* ---------------- عرض الحالة ---------------- */
const REWARD_TEXT = {
  spin: (v) => `+${v} لفة`,
  money: (v) => `+${v} جنيه`,
  points: (v) => `+${v} نقطة`,
};
const TYPE_TEXT = { subscribe: "اشتراك", download: "تحميل", interact: "تفاعل" };

function renderTasks() {
  const list = $("taskList");
  if (!state.tasks || !state.tasks.length) {
    list.innerHTML = `<li class="task-empty">مفيش مهام دلوقتي — تابعنا قريب</li>`;
    return;
  }
  list.innerHTML = state.tasks
    .map((t) => {
      const reward = (REWARD_TEXT[t.reward_kind] || REWARD_TEXT.points)(t.reward_value);
      return `<li class="task-card">
        <div>
          <b>${t.title}</b>
          <span>${TYPE_TEXT[t.type] || "مهمة"}</span>
          <span class="t-reward">${reward}</span>
        </div>
        <button type="button" class="ghost-btn ${t.done ? "done" : ""}" data-task="${t.id}" ${t.done ? "disabled" : ""}>
          ${t.done ? "خلصت" : "ابدأ"}
        </button>
      </li>`;
    })
    .join("");

  list.querySelectorAll("[data-task]").forEach((b) => {
    if (!b.disabled) b.addEventListener("click", () => doTask(b.dataset.task));
  });
}

function render() {
  const b = state.balance.toFixed(2);
  $("balance").textContent = b;
  $("balanceWallet").textContent = b;
  $("balanceAccount").textContent = b;
  $("points").textContent = state.points;
  $("pointsAccount").textContent = state.points;
  $("spins").textContent = state.spins_left;
  $("spinsAccount").textContent = state.spins_left;
  $("userName").textContent = state.name || "عمرو";
  $("spinBtn").disabled = state.spins_left <= 0 || spinning;

  const need = state.invites_per_spin || 3;
  const done = state.invites % need;
  $("invites").textContent = done === 0 && state.invites > 0 ? need : done;
  $("invitesNeed").textContent = need;
  $("invitesBar").style.width = `${Math.min(100, ((done === 0 && state.invites > 0 ? need : done) / need) * 100)}%`;

  renderTasks();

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
  buildWheel(data.segments);
  render();
}

/* ---------------- اللفة ---------------- */
async function spin() {
  if (spinning || state.spins_left <= 0) return;
  spinning = true;
  $("spinBtn").disabled = true;

  const res = await api("/api/spin", { method: "POST" });
  const result = await res.json();

  if (!result.ok) {
    spinning = false;
    const m = result.message || { title: "مش دلوقتي", text: result.error || "" };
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
}

/* ---------------- التنقل ---------------- */
function go(view) {
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("is-active"));
  const el = document.getElementById("view-" + view);
  if (el) el.classList.add("is-active");
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("is-on", t.dataset.view === view));
  window.scrollTo({ top: 0, behavior: "smooth" });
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
    body: JSON.stringify({ amount, method }),
  });
  const data = await res.json();

  if (!data.ok) {
    msg.textContent = data.error;
    msg.classList.add("err");
    return;
  }
  msg.textContent = data.message;
  msg.classList.add("ok");
  $("amount").value = "";
  state.balance = data.balance;
  render();
  refresh();
}

async function doTask(id) {
  const res = await api(`/api/task/${id}`, { method: "POST" });
  const data = await res.json();
  if (data.ok) await refresh();
  else showSheet("nothing", "خلاص", data.error);
}

async function invite() {
  const res = await api("/api/invite", { method: "POST" });
  const data = await res.json();
  await refresh();
  if (data.got_spin) {
    const m = data.message || { title: "خدت لفة", text: "كمّلت دعواتك — لفة زيادة في العجلة" };
    showSheet("win", m.title, m.text);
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

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => go(t.dataset.view)));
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
