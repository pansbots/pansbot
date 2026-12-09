# PansShop Bot (Telegram + Mini App)

Maishiy tovarlar do'koni: Telegram bot + mini ilova (katalog, savat). To'lov — karta raqamiga o'tkazma, mijoz chekni botga rasm qilib yuboradi, admin tasdiqlaydi.

## Tuzilma
- `bot.py` — bot (aiogram 3) + mini ilova uchun API (`/api/catalog`, `/api/photo/<id>`), bitta jarayonda
- `docs/index.html` — mini ilova (GitHub Pages'da turadi)
- `Dockerfile`, `requirements.txt`, `.env.example`

## Ishga tushirish
1. **@BotFather** da bot yarating (`/newbot`, nomi `pansshopbot`) va tokenni oling.
2. Kodni GitHub repo'ga yuklang.
3. **Mini ilova:** repo → Settings → Pages → Branch: `main`, papka: `/docs`. Manzil: `https://USERNAME.github.io/REPO/` — bu `WEBAPP_URL`.
4. **Bot serveri:** GitHub botni o'zi ishlatmaydi. Repo'ni Render / Railway / Koyeb ga ulang (Docker), o'zgaruvchilarni `.env.example` dagidek kiriting. Servis bergan `https://...` manzil — bu `API_URL`.
   - SQLite bazasi serverda saqlanadi: bepul/vaqtincha diskda ma'lumot o'chib ketishi mumkin. Doimiy disk (volume) ulang va `DB_PATH=/data/shop.db` qiling, yoki arzon VPS ishlating.
   - VPS'da API uchun HTTPS kerak (masalan, Caddy yoki nginx + Let's Encrypt).
5. Lokal sinash: `cp .env.example .env`, to'ldiring, `pip install -r requirements.txt`, `python bot.py`.

## Admin (`ADMIN_IDS` dagi ID lar)
- `/admin` — panel
- `/addcat Sochiqlar | Полотенца` — kategoriya, `/cats`, `/delcat ID`
- `/addproduct` — mahsulot: kategoriya → nomi (uz, ru) → narx → rasm (Telegram'dan yuboriladi)
- `/products` — ro'yxat / o'chirish, `/orders` — kutilayotgan buyurtmalar
- Yangi buyurtma va chek adminga keladi; ✅ / ❌ tugmalari mijozga xabar yuboradi
- `/broadcast matn`, `/ban ID`, `/unban ID`

## Oqim
Mini ilova → savat + ism/telefon/manzil → bot buyurtmani yaratadi (narxni bazadan qayta hisoblaydi) → karta rekvizitlari → mijoz chek yuboradi → admin tasdiqlaydi.
