import asyncio
import hashlib
import json
import logging
import os
import re
from datetime import datetime
from html import escape as esc
from pathlib import Path
from urllib.parse import urlencode

import sqlite3
from aiogram import BaseMiddleware, Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup, WebAppInfo)
from aiohttp import web
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
API_URL = os.getenv("API_URL", "").rstrip("/")
CARD_NUMBER = os.getenv("CARD_NUMBER", "")
CARD_OWNER = os.getenv("CARD_OWNER", "")
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", "data/shop.db")
PHOTO_DIR = Path(os.getenv("PHOTO_DIR", "data/photos"))

logging.basicConfig(level=logging.INFO)
dp = Dispatcher()
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
PHOTO_DIR.mkdir(parents=True, exist_ok=True)

# ---------------- Ma'lumotlar bazasi ----------------
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, lang TEXT,
    joined_at TEXT, banned INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS categories(
    id INTEGER PRIMARY KEY AUTOINCREMENT, name_uz TEXT, name_ru TEXT);
CREATE TABLE IF NOT EXISTS products(
    id INTEGER PRIMARY KEY AUTOINCREMENT, category_id INTEGER, name_uz TEXT,
    name_ru TEXT, price INTEGER, photo TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS orders(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, items TEXT, total INTEGER,
    name TEXT, phone TEXT, address TEXT, status TEXT, receipt TEXT, created_at TEXT);
""")
db.commit()


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def fmt(n) -> str:
    return f"{int(n):,}".replace(",", " ")


def add_user(m: Message) -> bool:
    u = m.from_user
    if db.execute("SELECT 1 FROM users WHERE id=?", (u.id,)).fetchone():
        return False
    db.execute("INSERT INTO users(id, username, full_name, joined_at) VALUES(?,?,?,?)",
               (u.id, u.username, u.full_name, now()))
    db.commit()
    return True


def get_lang(uid: int) -> str:
    r = db.execute("SELECT lang FROM users WHERE id=?", (uid,)).fetchone()
    return r["lang"] if r and r["lang"] in ("uz", "ru") else "uz"


def has_lang(uid: int) -> bool:
    r = db.execute("SELECT lang FROM users WHERE id=?", (uid,)).fetchone()
    return bool(r and r["lang"])


def is_banned(uid: int) -> bool:
    r = db.execute("SELECT banned FROM users WHERE id=?", (uid,)).fetchone()
    return bool(r and r["banned"])


def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


# ---------------- Matnlar ----------------
CHOOSE_LANG = "Tilni tanlang / Выберите язык:"
STATUS = {
    "uz": {"awaiting_receipt": "⏳ Chek kutilmoqda", "checking": "🔎 Tekshirilmoqda",
           "confirmed": "✅ Tasdiqlangan", "cancelled": "❌ Bekor qilingan"},
    "ru": {"awaiting_receipt": "⏳ Ожидаем чек", "checking": "🔎 Проверяется",
           "confirmed": "✅ Подтверждён", "cancelled": "❌ Отменён"},
}
T = {
    "uz": {
        "welcome": "Salom! 🛍 PansShop'ga xush kelibsiz.\nDo'konni ochish uchun pastdagi tugmani bosing.",
        "shop": "🛍 Do'kon", "orders": "📦 Buyurtmalarim", "lang": "🌐 Til",
        "order_created": ("✅ Buyurtma #{id} qabul qilindi.\n\n{items}\n\n💰 Jami: <b>{total}</b> so'm\n\n"
                          "💳 To'lov uchun karta:\n<code>{card}</code>\n{owner}\n\n"
                          "Pulni o'tkazing va chek rasmini shu yerga yuboring 📸"),
        "receipt_ok": "✅ Chek qabul qilindi. Admin tekshirgach xabar beramiz.",
        "no_order": "Chek yuborish uchun avval do'kondan buyurtma bering.",
        "confirmed": "✅ Buyurtma #{id} tasdiqlandi. Tez orada yetkazib beramiz!",
        "cancelled": "❌ Buyurtma #{id} bekor qilindi. Savollar bo'lsa admin bilan bog'laning.",
        "no_orders": "Hali buyurtma yo'q.",
        "bad_order": "Buyurtmani o'qib bo'lmadi. Do'kondan qaytadan urinib ko'ring.",
        "hint": "Do'konni ochish uchun pastdagi «🛍 Do'kon» tugmasini bosing.",
    },
    "ru": {
        "welcome": "Привет! 🛍 Добро пожаловать в PansShop.\nЧтобы открыть магазин, нажмите кнопку ниже.",
        "shop": "🛍 Магазин", "orders": "📦 Мои заказы", "lang": "🌐 Язык",
        "order_created": ("✅ Заказ #{id} принят.\n\n{items}\n\n💰 Итого: <b>{total}</b> сум\n\n"
                          "💳 Карта для оплаты:\n<code>{card}</code>\n{owner}\n\n"
                          "Переведите деньги и пришлите сюда фото чека 📸"),
        "receipt_ok": "✅ Чек получен. Сообщим, когда админ проверит.",
        "no_order": "Чтобы отправить чек, сначала оформите заказ в магазине.",
        "confirmed": "✅ Заказ #{id} подтверждён. Скоро доставим!",
        "cancelled": "❌ Заказ #{id} отменён. По вопросам свяжитесь с админом.",
        "no_orders": "Заказов пока нет.",
        "bad_order": "Не удалось прочитать заказ. Попробуйте ещё раз из магазина.",
        "hint": "Чтобы открыть магазин, нажмите кнопку «🛍 Магазин» внизу.",
    },
}
ORDERS_BTN = {T["uz"]["orders"], T["ru"]["orders"]}
LANG_BTN = {T["uz"]["lang"], T["ru"]["lang"]}


def main_kb(lang: str) -> ReplyKeyboardMarkup:
    url = f"{WEBAPP_URL}?{urlencode({'lang': lang, 'api': API_URL})}"
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=T[lang]["shop"], web_app=WebAppInfo(url=url))],
        [KeyboardButton(text=T[lang]["orders"]), KeyboardButton(text=T[lang]["lang"])],
    ])


def lang_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data="lang:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru")]])


class BanMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u and not is_admin(u.id) and is_banned(u.id):
            return
        return await handler(event, data)


dp.update.outer_middleware(BanMiddleware())


async def to_admins(bot: Bot, text: str, **kw):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, **kw)
        except TelegramAPIError:
            pass


def items_text(items: list, lang: str) -> str:
    return "\n".join(f"• {esc(i['name_' + lang])} × {i['qty']} = {fmt(i['price'] * i['qty'])}"
                     for i in items)


def order_text(o) -> str:
    items = json.loads(o["items"])
    return (f"🧾 <b>Buyurtma #{o['id']}</b>\n\n{items_text(items, 'uz')}\n\n"
            f"💰 Jami: <b>{fmt(o['total'])}</b> so'm\n\n"
            f"👤 <a href=\"tg://user?id={o['user_id']}\">{esc(o['name'])}</a>\n"
            f"📞 {esc(o['phone'])}\n📍 {esc(o['address'])}\n🆔 {o['user_id']}")


# ---------------- Foydalanuvchi qismi ----------------
@dp.message(CommandStart())
async def start(m: Message, bot: Bot, state: FSMContext):
    await state.clear()
    if add_user(m):
        u = m.from_user
        total = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        await to_admins(bot, f"🆕 Yangi foydalanuvchi!\n\n{esc(u.full_name)}\n"
                             f"@{u.username or '—'} | {u.id}\nJami: {total}")
    if not has_lang(m.from_user.id):
        return await m.answer(CHOOSE_LANG, reply_markup=lang_kb())
    lang = get_lang(m.from_user.id)
    await m.answer(T[lang]["welcome"], reply_markup=main_kb(lang))


@dp.message(F.text.in_(LANG_BTN))
async def change_lang(m: Message):
    await m.answer(CHOOSE_LANG, reply_markup=lang_kb())


@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(c: CallbackQuery):
    lang = c.data.split(":")[1]
    if lang not in ("uz", "ru"):
        return await c.answer()
    db.execute("UPDATE users SET lang=? WHERE id=?", (lang, c.from_user.id))
    db.commit()
    await c.message.answer(T[lang]["welcome"], reply_markup=main_kb(lang))
    await c.answer()


@dp.message(F.web_app_data)
async def on_order(m: Message, bot: Bot):
    lang = get_lang(m.from_user.id)
    try:
        d = json.loads(m.web_app_data.data)
        items, total = [], 0
        for it in d["items"][:50]:
            qty = int(it["qty"])
            p = db.execute("SELECT * FROM products WHERE id=? AND active=1", (int(it["id"]),)).fetchone()
            if not p or not 1 <= qty <= 99:
                continue
            total += p["price"] * qty
            items.append({"id": p["id"], "name_uz": p["name_uz"], "name_ru": p["name_ru"],
                          "price": p["price"], "qty": qty})
        name, phone, address = (str(d[k]).strip() for k in ("name", "phone", "address"))
        if not items or not name or not phone or not address:
            raise ValueError("bo'sh buyurtma")
    except Exception:
        logging.exception("Buyurtma xato")
        return await m.answer(T[lang]["bad_order"])
    cur = db.execute(
        "INSERT INTO orders(user_id, items, total, name, phone, address, status, created_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (m.from_user.id, json.dumps(items, ensure_ascii=False), total,
         name[:80], phone[:30], address[:300], "awaiting_receipt", now()))
    db.commit()
    oid = cur.lastrowid
    await m.answer(T[lang]["order_created"].format(
        id=oid, items=items_text(items, lang), total=fmt(total),
        card=esc(CARD_NUMBER), owner=esc(CARD_OWNER)))
    o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    await to_admins(bot, "🆕 Yangi buyurtma (chek kutilmoqda)\n\n" + order_text(o))


@dp.message(F.text.in_(ORDERS_BTN))
async def my_orders(m: Message):
    lang = get_lang(m.from_user.id)
    rows = db.execute("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                      (m.from_user.id,)).fetchall()
    if not rows:
        return await m.answer(T[lang]["no_orders"])
    await m.answer("\n".join(f"#{r['id']} • {fmt(r['total'])} • {STATUS[lang][r['status']]}" for r in rows))


# ---------------- Admin: mahsulot qo'shish (FSM) ----------------
class AddProduct(StatesGroup):
    category = State()
    name_uz = State()
    name_ru = State()
    price = State()
    photo = State()


@dp.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.")


@dp.message(Command("addproduct"))
async def add_product(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return
    cats = db.execute("SELECT * FROM categories ORDER BY id").fetchall()
    if not cats:
        return await m.answer("Avval kategoriya qo'shing: /addcat O'zbekcha nom | Русское название")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=c["name_uz"], callback_data=f"pc:{c['id']}")] for c in cats])
    await state.set_state(AddProduct.category)
    await m.answer("Kategoriyani tanlang (bekor qilish: /cancel):", reply_markup=kb)


@dp.callback_query(AddProduct.category, F.data.startswith("pc:"))
async def ap_category(c: CallbackQuery, state: FSMContext):
    await state.update_data(cat=int(c.data[3:]))
    await state.set_state(AddProduct.name_uz)
    await c.message.answer("Mahsulot nomi (o'zbekcha):")
    await c.answer()


@dp.message(AddProduct.name_uz, F.text)
async def ap_name_uz(m: Message, state: FSMContext):
    await state.update_data(name_uz=m.text.strip())
    await state.set_state(AddProduct.name_ru)
    await m.answer("Название товара (по-русски):")


@dp.message(AddProduct.name_ru, F.text)
async def ap_name_ru(m: Message, state: FSMContext):
    await state.update_data(name_ru=m.text.strip())
    await state.set_state(AddProduct.price)
    await m.answer("Narxi (so'mda, faqat raqam):")


@dp.message(AddProduct.price, F.text)
async def ap_price(m: Message, state: FSMContext):
    digits = re.sub(r"\D", "", m.text)
    if not digits or int(digits) <= 0:
        return await m.answer("Narxni raqam bilan yozing, masalan: 45000")
    await state.update_data(price=int(digits))
    await state.set_state(AddProduct.photo)
    await m.answer("Mahsulot rasmini yuboring 📸")


@dp.message(AddProduct.photo, F.photo)
async def ap_photo(m: Message, state: FSMContext):
    d = await state.get_data()
    db.execute("INSERT INTO products(category_id, name_uz, name_ru, price, photo) VALUES(?,?,?,?,?)",
               (d["cat"], d["name_uz"], d["name_ru"], d["price"], m.photo[-1].file_id))
    db.commit()
    await state.clear()
    await m.answer(f"✅ Qo'shildi: {esc(d['name_uz'])} — {fmt(d['price'])} so'm")


# ---------------- Chek ----------------
@dp.message(F.photo, StateFilter(None))
async def receipt(m: Message, bot: Bot):
    lang = get_lang(m.from_user.id)
    o = db.execute("SELECT * FROM orders WHERE user_id=? AND status='awaiting_receipt' "
                   "ORDER BY id DESC LIMIT 1", (m.from_user.id,)).fetchone()
    if not o:
        return await m.answer(T[lang]["no_order"])
    fid = m.photo[-1].file_id
    db.execute("UPDATE orders SET receipt=?, status='checking' WHERE id=?", (fid, o["id"]))
    db.commit()
    await m.answer(T[lang]["receipt_ok"])
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"ok:{o['id']}"),
        InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"no:{o['id']}")]])
    for admin in ADMIN_IDS:
        try:
            await bot.send_photo(admin, fid, caption=f"🧾 Chek — buyurtma #{o['id']}")
            await bot.send_message(admin, f"Buyurtma #{o['id']} • {fmt(o['total'])} so'm\n"
                                          f"{esc(o['name'])} • {esc(o['phone'])}", reply_markup=kb)
        except TelegramAPIError:
            pass


@dp.callback_query(F.data.regexp(r"^(ok|no):\d+$"))
async def decide(c: CallbackQuery, bot: Bot):
    if not is_admin(c.from_user.id):
        return await c.answer()
    act, oid = c.data.split(":")
    o = db.execute("SELECT * FROM orders WHERE id=?", (int(oid),)).fetchone()
    if not o or o["status"] != "checking":
        return await c.answer("Bu buyurtma allaqachon hal qilingan.", show_alert=True)
    status = "confirmed" if act == "ok" else "cancelled"
    db.execute("UPDATE orders SET status=? WHERE id=?", (status, o["id"]))
    db.commit()
    try:
        await bot.send_message(o["user_id"], T[get_lang(o["user_id"])][status].format(id=o["id"]))
    except TelegramAPIError:
        pass
    mark = "✅ Tasdiqlandi" if act == "ok" else "❌ Bekor qilindi"
    try:
        await c.message.edit_text(f"{c.message.html_text}\n\n{mark}")
    except TelegramAPIError:
        pass
    await c.answer()


# ---------------- Admin panel ----------------
def admin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📊 Statistika", callback_data="stats"),
        InlineKeyboardButton(text="📦 Mahsulotlar", callback_data="plist")]])


@dp.message(Command("admin"))
async def admin_panel(m: Message):
    if not is_admin(m.from_user.id):
        return
    await m.answer(
        "🛠 Admin panel\n\n"
        "/addcat Nomi uz | Название ru — kategoriya qo'shish\n"
        "/cats — kategoriyalar\n/delcat ID — kategoriyani o'chirish\n"
        "/addproduct — mahsulot qo'shish (rasm bilan)\n"
        "/products — mahsulotlar / o'chirish\n"
        "/orders — kutilayotgan buyurtmalar\n"
        "/broadcast matn — hammaga xabar\n"
        "/ban ID, /unban ID", reply_markup=admin_kb())


@dp.message(Command("addcat"))
async def add_cat(m: Message):
    if not is_admin(m.from_user.id):
        return
    parts = [p.strip() for p in m.text.partition(" ")[2].split("|")]
    if len(parts) != 2 or not all(parts):
        return await m.answer("Ishlatish: /addcat Sochiqlar | Полотенца")
    db.execute("INSERT INTO categories(name_uz, name_ru) VALUES(?,?)", parts)
    db.commit()
    await m.answer("✅ Kategoriya qo'shildi.")


@dp.message(Command("cats"))
async def list_cats(m: Message):
    if not is_admin(m.from_user.id):
        return
    rows = db.execute("SELECT * FROM categories ORDER BY id").fetchall()
    await m.answer("\n".join(f"{r['id']}. {esc(r['name_uz'])} / {esc(r['name_ru'])}" for r in rows)
                   or "Kategoriya yo'q. /addcat")


@dp.message(Command("delcat"))
async def del_cat(m: Message):
    if not is_admin(m.from_user.id):
        return
    parts = m.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await m.answer("Ishlatish: /delcat ID")
    db.execute("DELETE FROM products WHERE category_id=?", (int(parts[1]),))
    db.execute("DELETE FROM categories WHERE id=?", (int(parts[1]),))
    db.commit()
    await m.answer("Kategoriya va undagi mahsulotlar o'chirildi.")


def products_view():
    rows = db.execute("SELECT id, name_uz, price FROM products WHERE active=1 "
                      "ORDER BY id DESC LIMIT 40").fetchall()
    if not rows:
        return "Mahsulot yo'q. /addproduct", None
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
        text=f"🗑 {r['name_uz']} — {fmt(r['price'])}", callback_data=f"delp:{r['id']}")] for r in rows])
    return "Mahsulotlar (o'chirish uchun bosing):", kb


@dp.message(Command("products"))
async def list_products(m: Message):
    if is_admin(m.from_user.id):
        text, kb = products_view()
        await m.answer(text, reply_markup=kb)


@dp.callback_query(F.data == "plist")
async def cb_plist(c: CallbackQuery):
    if is_admin(c.from_user.id):
        text, kb = products_view()
        await c.message.answer(text, reply_markup=kb)
    await c.answer()


@dp.callback_query(F.data.startswith("delp:"))
async def cb_delp(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    db.execute("UPDATE products SET active=0 WHERE id=?", (int(c.data[5:]),))
    db.commit()
    text, kb = products_view()
    await c.message.edit_text(text, reply_markup=kb)
    await c.answer("O'chirildi")


@dp.message(Command("orders"))
async def admin_orders(m: Message):
    if not is_admin(m.from_user.id):
        return
    rows = db.execute("SELECT * FROM orders WHERE status IN ('awaiting_receipt','checking') "
                      "ORDER BY id DESC LIMIT 15").fetchall()
    await m.answer("\n".join(f"#{r['id']} • {esc(r['name'])} • {fmt(r['total'])} • "
                             f"{STATUS['uz'][r['status']]}" for r in rows) or "Kutilayotgan buyurtma yo'q.")


@dp.callback_query(F.data == "stats")
async def cb_stats(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    def q(sql, *a):
        return db.execute(sql, a).fetchone()[0]
    today = datetime.now().strftime("%Y-%m-%d") + "%"
    pending = q("SELECT COUNT(*) FROM orders WHERE status IN ('awaiting_receipt','checking')")
    revenue = q("SELECT COALESCE(SUM(total),0) FROM orders WHERE status='confirmed'")
    await c.message.answer(
        "📊 Statistika\n\n"
        f"Foydalanuvchilar: {q('SELECT COUNT(*) FROM users')}\n"
        f"Bugun qo'shilgan: {q('SELECT COUNT(*) FROM users WHERE joined_at LIKE ?', today)}\n"
        f"Bloklangan: {q('SELECT COUNT(*) FROM users WHERE banned=1')}\n"
        f"Buyurtmalar: {q('SELECT COUNT(*) FROM orders')}\n"
        f"Kutilayotgan: {pending}\n"
        f"Tasdiqlangan summa: {fmt(revenue)} so'm")
    await c.answer()


@dp.message(Command("broadcast"))
async def broadcast(m: Message, bot: Bot):
    if not is_admin(m.from_user.id):
        return
    text = m.text.partition(" ")[2].strip()
    if not text:
        return await m.answer("Ishlatish: /broadcast xabar matni")
    ids = [r[0] for r in db.execute("SELECT id FROM users WHERE banned=0")]
    ok = 0
    for uid in ids:
        try:
            await bot.send_message(uid, esc(text))
            ok += 1
        except TelegramAPIError:
            pass
        await asyncio.sleep(0.05)
    await m.answer(f"Yuborildi: {ok}/{len(ids)}")


@dp.message(Command("ban", "unban"))
async def ban(m: Message):
    if not is_admin(m.from_user.id):
        return
    parts = m.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        return await m.answer("Ishlatish: /ban ID yoki /unban ID")
    db.execute("UPDATE users SET banned=? WHERE id=?", (1 if parts[0].startswith("/ban") else 0, int(parts[1])))
    db.commit()
    await m.answer("Bajarildi ✅")


@dp.message(F.text & ~F.text.startswith("/"), StateFilter(None))
async def other(m: Message):
    await m.answer(T[get_lang(m.from_user.id)]["hint"])


# ---------------- Mini ilova uchun API ----------------
@web.middleware
async def cors(request: web.Request, handler):
    try:
        resp = web.Response() if request.method == "OPTIONS" else await handler(request)
    except web.HTTPException as e:
        resp = e
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


async def api_health(request: web.Request):
    return web.Response(text="ok")


async def api_catalog(request: web.Request):
    cats = [dict(r) for r in db.execute("SELECT id, name_uz, name_ru FROM categories ORDER BY id")]
    prods = [dict(r) for r in db.execute(
        "SELECT id, category_id, name_uz, name_ru, price, (photo IS NOT NULL) AS photo "
        "FROM products WHERE active=1 ORDER BY id DESC")]
    return web.json_response({"categories": cats, "products": prods},
                             headers={"Cache-Control": "no-cache"})


async def api_photo(request: web.Request):
    pid = request.match_info["pid"]
    r = db.execute("SELECT photo FROM products WHERE id=? AND photo IS NOT NULL",
                   (pid,)).fetchone() if pid.isdigit() else None
    if not r:
        raise web.HTTPNotFound()
    path = PHOTO_DIR / (hashlib.sha1(r["photo"].encode()).hexdigest() + ".jpg")
    if not path.exists():
        buf = await request.app["bot"].download(r["photo"])
        path.write_bytes(buf.read())
    return web.FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


async def main():
    if not BOT_TOKEN or not WEBAPP_URL or not API_URL:
        raise SystemExit("BOT_TOKEN, WEBAPP_URL va API_URL .env faylida bo'lishi kerak")
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    app = web.Application(middlewares=[cors])
    app["bot"] = bot
    app.add_routes([web.get("/", api_health), web.get("/api/catalog", api_catalog),
                    web.get("/api/photo/{pid}", api_photo)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    logging.info("API :%s da ishlayapti", PORT)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
