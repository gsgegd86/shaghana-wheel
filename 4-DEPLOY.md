# النشر مجانًا (من غير كارت)

المسار: **GitHub** (الكود) + **Neon** (قاعدة البيانات) + **Render** (السيرفر).
التلاتة مجانيين ومش بيطلبوا كارت. لو أي واحد فيهم طلب كارت، وقفنا وندور على بديل.

## 1) الكود على GitHub

ارفع كل الملفات في الريبو `shaghana-wheel` (Public) — كلها في نفس الفولدر،
مفيش فولدرات: `main.py` · `store.py` · `requirements.txt` · `render.yaml` ·
`Procfile` · `Dockerfile` · `README.md` · `DEPLOY.md` · `index.html` ·
`admin.html` · `app.js` · `admin.js` · `style.css` · `admin.css`

## 2) قاعدة البيانات (Neon — مجاني، من غير كارت)

1. neon.com → **Sign up** → **Continue with GitHub**.
2. اعمل مشروع جديد، واختار أقرب ريجن.
3. من **Connect** هتلاقي رابط زي:
   `postgresql://user:pass@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`
4. ده اللي هتحطه في `DATABASE_URL` على Render.

الخطة المجانية: ١ جيجا تخزين، مش بتنتهي، والكمبيوتر بيقف لما مفيش استخدام
وبيقوم لوحده أول طلب.

## 3) السيرفر (Render — مجاني، من غير كارت)

1. render.com → **Get Started** → **Continue with GitHub**.
2. **New +** → **Web Service** → اختار ريبو `shaghana-wheel`.
3. الإعدادات:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
   - **Instance Type:** Free
4. **Environment** → ضيف:
   - `BOT_TOKEN` = توكن البوت (سري، مبيظهرش في الكود ولا في الريبو)
   - `DATABASE_URL` = رابط Neon
   - `ADMIN_TELEGRAM_IDS` = `7692467845`
5. **Create Web Service** واستنى البيلد.

## 4) بعد النشر

- التطبيق: `https://<اسم-الخدمة>.onrender.com/`
- لازم يتفتح من جوه تليجرام. بره تليجرام هيظهر «افتح التطبيق من تليجرام»،
  وده المقصود: اللينك لوحده مش بيدخل حد.
- زرار المنيو في البوت بيتظبط على اللينك من Bot API:
  `setChatMenuButton` بالنوع `web_app`.

## حاجات لازم تعرفها

- **الخدمة المجانية بتنام** بعد ١٥ دقيقة من غير زيارات، وأول فتح بعد النوم
  بياخد حوالي دقيقة. البيانات مش بتضيع بالنوم، لأنها في قاعدة البيانات.
- **نسخة احتياطية كل ساعة** بتتخزن (آخر ٢٤ نسخة)، والبوت بيبعت نسخة للشات
  مرة في اليوم أو أول ما الإعدادات/اللاعبين يتغيروا. الاسترجاع من اللوحة.
- **مفيش فلوس حقيقية**: السحب بيسجل طلب ويخصم من الرصيد بس، مفيش أي تحويل.

## لو Render رفض من غير كارت

البديل: **Vercel Hobby** — مجاني ومن غير كارت، بس FastAPI بيشتغل كـ Function
(محتاج `api/index.py` + `mangum`) والملفات الثابتة بتتحط في `public/`،
وقاعدة البيانات تفضل Neon.
