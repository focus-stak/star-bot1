import asyncio
import sqlite3
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from fragment_api_lib.v3 import FragmentAPIv3

# ================= НАСТРОЙКИ (ЗАПОЛНИ ЭТИ 5 СТРОЧЕК) =================

# 1. Новый токен твоего бота из @BotFather (внутри кавычек)
BOT_TOKEN = "9192304978:AAGV_pMQkgjFVBwvBYba"

# 2. Твой личный числовой ID из @userinfobot (БЕЗ кавычек, просто цифры!)
ADMIN_ID = 187161494

# 3. 24 секретных слова от отдельного кошелька Tonkeeper через пробел (внутри кавычек)
TON_SEED = "слово1 слово2 слово3 ... слово24"

# 4. Токен из @CryptoBot -> Crypto Pay -> API Token (внутри кавычек)
CRYPTOBOT_TOKEN = "710290:AARxVGr6qQf2H3RUjE"

# 5. Твой юзернейм для кнопки «Поддержка» (внутри кавычек, БЕЗ знака @)
SUPPORT_USERNAME = "F_N_K_S"

# =====================================================================

WEBAPP_URL = ""  # Оставь пустым — админка будет работать прямо кнопками внутри бота
WEB_PORT = 8080

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

fragment = FragmentAPIv3(
    mnemonic=TON_SEED,
    wallet_type="v5r1",  # Если используешь старый кошелек v4 — поменяй на "v4r2"
    trust={"max_ton_per_order": 50}
)

# === БАЗА ДАННЫХ И НАСТРОЙКИ ===
def init_db():
    conn = sqlite3.connect("shop.db")
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS processed_orders (
            invoice_id TEXT PRIMARY KEY,
            user_id INTEGER,
            username TEXT,
            amount INTEGER
        )
    """)
    defaults = {
        "sell_price": "0.018",   # Начальная цена продажи 1 звезды (USDT)
        "buy_price": "0.012",    # Начальная цена скупки 1 звезды (USDT)
        "vpn_enabled": "0",      # 0 - скрыто, 1 - показано в меню
        "vpn_text": "🛡 <b>Скоростной VPN (VLESS / WireGuard)</b>\n\nСкоро открытие! Следите за новостями."
    }
    for k, v in defaults.items():
        cur.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()

def get_setting(key: str) -> str:
    conn = sqlite3.connect("shop.db")
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else ""

def set_setting(key: str, value: str):
    conn = sqlite3.connect("shop.db")
    cur = conn.cursor()
    cur.execute("REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    conn.commit()
    conn.close()

def is_order_processed(invoice_id: str) -> bool:
    conn = sqlite3.connect("shop.db")
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM processed_orders WHERE invoice_id = ?", (invoice_id,))
    exists = cur.fetchone() is not None
    conn.close()
    return exists

def mark_order_processed(invoice_id: str, user_id: int, username: str, amount: int):
    conn = sqlite3.connect("shop.db")
    cur = conn.cursor()
    cur.execute("INSERT OR IGNORE INTO processed_orders VALUES (?, ?, ?, ?)", (invoice_id, user_id, username, amount))
    conn.commit()
    conn.close()

# === СОСТОЯНИЯ ДИАЛОГА ===
class ShopStates(StatesGroup):
    buy_username = State()
    buy_amount = State()
    sell_amount = State()
    sell_wallet = State()
    admin_edit_sell = State()
    admin_edit_buy = State()

# === API CRYPTOBOT ===
async def create_cryptobot_invoice(amount_usdt: float, desc: str):
    url = "https://crypt.bot"
    headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
    data = {"asset": "USDT", "amount": str(round(amount_usdt, 2)), "description": desc}
    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=data) as resp:
            res = await resp.json()
            if res.get("ok"):
                return str(res["result"]["invoice_id"]), res["result"]["bot_invoice_url"]
    return None, None

async def check_cryptobot_invoice(invoice_id: str) -> bool:
    url = f"https://crypt.bot{invoice_id}"
    headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            res = await resp.json()
            if res.get("ok") and res["result"]["items"]:
                return res["result"]["items"][0]["status"] == "paid"
    return False

# === ВСТРОЕННЫЙ MINI APP (HTML ИНТЕРФЕЙС АДМИНКИ) ===
MINI_APP_HTML = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Панель управления</title>
    <script src="https://telegram.org"></script>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, sans-serif; background: var(--tg-theme-bg-color, #181818); color: var(--tg-theme-text-color, #fff); padding: 16px; margin: 0; }
        .card { background: var(--tg-theme-secondary-bg-color, #242424); border-radius: 14px; padding: 16px; margin-bottom: 14px; }
        h2 { margin-top: 0; font-size: 18px; }
        label { display: block; font-size: 13px; opacity: 0.8; margin-bottom: 6px; }
        input[type="number"] { width: 100%; box-sizing: border-box; padding: 12px; border-radius: 10px; border: 1px solid #444; background: #121212; color: #fff; font-size: 16px; margin-bottom: 12px; }
        .row { display: flex; justify-content: space-between; align-items: center; }
        button { width: 100%; padding: 14px; border: none; border-radius: 12px; background: var(--tg-theme-button-color, #2ea6ff); color: var(--tg-theme-button-text-color, #fff); font-size: 16px; font-weight: bold; cursor: pointer; }
    </style>
</head>
<body>
    <div class="card">
        <h2>⭐️ Курс Telegram Stars (USDT)</h2>
        <label>Цена продажи (за 1 звезду):</label>
        <input type="number" step="0.0001" id="sell_price">
        <label>Цена скупки у юзеров (за 1 звезду):</label>
        <input type="number" step="0.0001" id="buy_price">
    </div>
    <div class="card">
        <h2>🧩 Модули и сервисы</h2>
        <div class="row">
            <span>Раздел «🛡 VPN и сервисы»</span>
            <input type="checkbox" id="vpn_enabled" style="width: 22px; height: 22px;">
        </div>
    </div>
    <button onclick="saveSettings()">💾 Сохранить изменения</button>

    <script>
        const tg = window.Telegram.WebApp;
        tg.expand();

        fetch('/api/settings').then(r => r.json()).then(data => {
            document.getElementById('sell_price').value = data.sell_price;
            document.getElementById('buy_price').value = data.buy_price;
            document.getElementById('vpn_enabled').checked = data.vpn_enabled === "1";
        });

        function saveSettings() {
            const payload = {
                initData: tg.initData,
                sell_price: document.getElementById('sell_price').value,
                buy_price: document.getElementById('buy_price').value,
                vpn_enabled: document.getElementById('vpn_enabled').checked ? "1" : "0"
            };
            fetch('/api/settings', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(payload)
            }).then(() => {
                tg.showAlert('✅ Настройки успешно обновлены!');
                tg.close();
            });
        }
    </script>
</body>
</html>
"""

async def handle_webapp_index(request):
    return web.Response(text=MINI_APP_HTML, content_type="text/html")

async def handle_get_settings(request):
    return web.json_response({
        "sell_price": get_setting("sell_price"),
        "buy_price": get_setting("buy_price"),
        "vpn_enabled": get_setting("vpn_enabled")
    })

async def handle_post_settings(request):
    data = await request.json()
    if data.get("sell_price"):
        set_setting("sell_price", float(data["sell_price"]))
    if data.get("buy_price"):
        set_setting("buy_price", float(data["buy_price"]))
    if "vpn_enabled" in data:
        set_setting("vpn_enabled", data["vpn_enabled"])
    return web.json_response({"ok": True})

# === ГЛАВНОЕ МЕНЮ И АДМИН-ПЛАШКА ===
def get_main_kb(user_id: int) -> InlineKeyboardMarkup:
    sell_p = get_setting("sell_price")
    buy_p = get_setting("buy_price")
    buttons = [
        [InlineKeyboardButton(text=f"⭐️ Купить звёзды ({sell_p}$ / шт)", callback_data="menu_buy")],
        [InlineKeyboardButton(text=f"💰 Продать нам звёзды ({buy_p}$ / шт)", callback_data="menu_sell")]
    ]
    if get_setting("vpn_enabled") == "1":
        buttons.append([InlineKeyboardButton(text="🛡 VPN и сервисы", callback_data="menu_vpn")])

    buttons.append([InlineKeyboardButton(text="🆘 Поддержка", url=f"https://t.me{SUPPORT_USERNAME}")])

    if user_id == ADMIN_ID:
        if WEBAPP_URL:
            buttons.append([InlineKeyboardButton(text="⚙️ Открыть панель управления (App)", web_app=WebAppInfo(url=WEBAPP_URL))])
        else:
            buttons.append([InlineKeyboardButton(text="⚙️ Управление ценами и модулями", callback_data="admin_panel")])

    return InlineKeyboardMarkup(inline_keyboard=buttons)

@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 <b>Цифровой маркет Telegram Stars & Сервисов</b>\n\n"
        "• Автоматическая отправка звёзд через Fragment\n"
        "• Выкуп ваших звёзд по выгодному курсу\n"
        "• Работаем 24/7",
        reply_markup=get_main_kb(message.from_user.id),
        parse_mode="HTML"
    )

# === ВСТРОЕННАЯ АДМИН-ПАНЕЛЬ ===
@dp.callback_query(F.data == "admin_panel")
async def open_admin_panel(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    sell_p = get_setting("sell_price")
    buy_p = get_setting("buy_price")
    vpn_st = "ВКЛ ✅" if get_setting("vpn_enabled") == "1" else "ВЫКЛ ❌"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✏️ Цена продажи: {sell_p}$", callback_data="adm_set_sell")],
        [InlineKeyboardButton(text=f"✏️ Цена скупки: {buy_p}$", callback_data="adm_set_buy")],
        [InlineKeyboardButton(text=f"🛡 Модуль VPN: {vpn_st}", callback_data="adm_toggle_vpn")],
        [InlineKeyboardButton(text="👛 Кошелек Fragment", callback_data="adm_wallet")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="back_home")]
    ])
    await callback.message.edit_text("⚙️ <b>Панель управления магазином</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "adm_toggle_vpn")
async def toggle_vpn(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    new_val = "0" if get_setting("vpn_enabled") == "1" else "1"
    set_setting("vpn_enabled", new_val)
    await open_admin_panel(callback)

@dp.callback_query(F.data == "adm_wallet")
async def show_wallet(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    await callback.message.answer(f"👛 Адрес TON-кошелька:\n<code>{fragment.address}</code>", parse_mode="HTML")

@dp.callback_query(F.data.in_({"adm_set_sell", "adm_set_buy"}))
async def ask_new_price(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target = "продажи" if callback.data == "adm_set_sell" else "скупки"
    await callback.message.edit_text(f"✍️ Введите новую цену <b>{target}</b> 1 звезды в USDT (например, <code>0.0175</code>):", parse_mode="HTML")
    await state.set_state(ShopStates.admin_edit_sell if callback.data == "adm_set_sell" else ShopStates.admin_edit_buy)

@dp.message(ShopStates.admin_edit_sell)
async def save_sell_price(message: types.Message, state: FSMContext):
    try:
        val = float(message.text.replace(",", "."))
        set_setting("sell_price", val)
        await state.clear()
        await message.answer(f"✅ Новая цена продажи установлена: <b>{val}$</b>", reply_markup=get_main_kb(message.from_user.id), parse_mode="HTML")
    except ValueError:
        await message.answer("❌ Введите корректное число (например, 0.018):")

@dp.message(ShopStates.admin_edit_buy)
async def save_buy_price(message: types.Message, state: FSMContext):
    try:
        val = float(message.text.replace(",", "."))
        set_setting("buy_price", val)
        await state.clear()
        await message.answer(f"✅ Новая цена скупки установлена: <b>{val}$</b>", reply_markup=get_main_kb(message.from_user.id), parse_mode="HTML")
    except ValueError:
        await message.answer("❌ Введите корректное число (например, 0.012):")

@dp.callback_query(F.data == "back_home")
async def go_home(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text(
        "👋 <b>Цифровой маркет Telegram Stars & Сервисов</b>",
        reply_markup=get_main_kb(callback.from_user.id),
        parse_mode="HTML"
    )

# === ВЕТКА 1: ПОКУПКА ЗВЁЗД КЛИЕНТОМ ===
@dp.callback_query(F.data == "menu_buy")
async def start_buy(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text("✍️ Введите <b>@username</b> получателя звёзд:", parse_mode="HTML")
    await state.set_state(ShopStates.buy_username)

@dp.message(ShopStates.buy_username)
async def get_buy_username(message: types.Message, state: FSMContext):
    username = message.text.strip().lstrip("@")
    if len(username) < 4 or " " in username:
        await message.answer("❌ Некорректный юзернейм. Попробуйте ещё раз:")
        return
    await state.update_data(username=username)
    await message.answer("🔢 Введите количество звёзд (минимум <b>50</b>):", parse_mode="HTML")
    await state.set_state(ShopStates.buy_amount)

@dp.message(ShopStates.buy_amount)
async def process_buy_amount(message: types.Message, state: FSMContext):
    if not message.text.isdigit() or int(message.text) < 50:
        await message.answer("❌ Введите целое число от 50:")
        return

    amount = int(message.text)
    data = await state.get_data()
    username = data["username"]
    price = float(get_setting("sell_price"))
    total_usdt = round(amount * price, 2)

    inv_id, pay_url = await create_cryptobot_invoice(total_usdt, f"{amount} Stars for @{username}")
    if not pay_url:
        await message.answer("⚠️ Ошибка создания счёта CryptoBot.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"💎 Оплатить {total_usdt} USDT", url=pay_url)],
        [InlineKeyboardButton(text="✅ Проверить оплату", callback_data=f"chk:{inv_id}:{username}:{amount}")]
    ])
    await message.answer(
        f"🧾 <b>Заказ на покупку звёзд:</b>\n"
        f"👤 Получатель: @{username}\n"
        f"⭐️ Количество: <b>{amount} шт.</b>\n"
        f"💰 К оплате: <b>{total_usdt} USDT</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )
    await state.clear()

@dp.callback_query(F.data.startswith("chk:"))
async def verify_buy(callback: types.CallbackQuery):
    _, inv_id, username, amount_str = callback.data.split(":")
    amount = int(amount_str)

    if is_order_processed(inv_id):
        await callback.answer("✅ Заказ уже выполнен!", show_alert=True)
        return

    if not await check_cryptobot_invoice(inv_id):
        await callback.answer("⏳ Оплата пока не поступила.", show_alert=True)
        return

    mark_order_processed(inv_id, callback.from_user.id, username, amount)
    await callback.message.edit_text(f"⏳ Оплата получена! Отправляю <b>{amount} ⭐️</b> для @{username}...", parse_mode="HTML")

    try:
        res = await asyncio.to_thread(fragment.buy, "stars", username, amount, kyc=False)
        if res.get("success"):
            await callback.message.edit_text(f"🎉 <b>Готово!</b> {amount} ⭐️ отправлены пользователю @{username}.", parse_mode="HTML")
            await bot.send_message(ADMIN_ID, f"💰 Продано {amount} ⭐️ для @{username} (Чек #{inv_id})")
        else:
            await callback.message.edit_text(f"⚠️ Задержка на Fragment. Обратитесь в поддержку, чек: <code>{inv_id}</code>", parse_mode="HTML")
            await bot.send_message(ADMIN_ID, f"🚨 Ошибка Fragment по чеку {inv_id}: {res}")
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка отправки. Чек: <code>{inv_id}</code>", parse_mode="HTML")
        await bot.send_message(ADMIN_ID, f"🚨 Сбой по чеку {inv_id}: {e}")

# === ВЕТКА 2: СКУПКА ЗВЁЗД У ПОЛЬЗОВАТЕЛЕЙ ===
@dp.callback_query(F.data == "menu_sell")
async def start_sell(callback: types.CallbackQuery, state: FSMContext):
    buy_p = get_setting("buy_price")
    await callback.message.edit_text(
        f"💰 <b>Продажа звёзд нашему сервису</b>\n"
        f"Текущий курс выкупа: <b>{buy_p}$ за 1 ⭐️</b>\n\n"
        f"🔢 Сколько звёзд вы хотите продать? (минимум 100):",
        parse_mode="HTML"
    )
    await state.set_state(ShopStates.sell_amount)

@dp.message(ShopStates.sell_amount)
async def get_sell_amount(message: types.Message, state: FSMContext):
    if not message.text.isdigit() or int(message.text) < 100:
        await message.answer("❌ Введите число от 100 звёзд:")
        return
    amount = int(message.text)
    buy_p = float(get_setting("buy_price"))
    payout = round(amount * buy_p, 2)
    await state.update_data(sell_amount=amount, payout=payout)
    await message.answer(
        f"💵 Мы выплатим вам: <b>{payout} USDT</b>\n\n"
        f"✍️ Укажите ваш <b>TON-кошелек</b> или <b>@username</b> для выплаты через CryptoBot:",
        parse_mode="HTML"
    )
    await state.set_state(ShopStates.sell_wallet)

@dp.message(ShopStates.sell_wallet)
async def finish_sell_request(message: types.Message, state: FSMContext):
    data = await state.get_data()
    amount = data["sell_amount"]
    payout = data["payout"]
    wallet = message.text.strip()
    user = message.from_user

    await state.clear()
    await message.answer(
        "✅ <b>Заявка на продажу создана!</b>\n"
        "Оператор свяжется с вами в ближайшее время для передачи звёзд и моментальной выплаты.",
        reply_markup=get_main_kb(user.id),
        parse_mode="HTML"
    )

    seller_link = f"@{user.username}" if user.username else f"<a href='tg://user?id={user.id}'>Профиль</a>"
    await bot.send_message(
        ADMIN_ID,
        f"📥 <b>Новая заявка на СКУПКУ звёзд!</b>\n\n"
        f"👤 Продавец: {seller_link} (ID: <code>{user.id}</code>)\n"
        f"⭐️ Количество: <b>{amount} шт.</b>\n"
        f"💵 К выплате: <b>{payout} USDT</b>\n"
        f"👛 Реквизиты: <code>{wallet}</code>",
        parse_mode="HTML"
    )

# === ВЕТКА 3: МОДУЛЬ VPN И ДРУГИХ СЕРВИСОВ ===
@dp.callback_query(F.data == "menu_vpn")
async def open_vpn_module(callback: types.CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_home")]
    ])
    await callback.message.edit_text(get_setting("vpn_text"), reply_markup=kb, parse_mode="HTML")

# === ЗАПУСК БОТА И ВЕБ-СЕРВЕРА MINI APP ===
async def main():
    init_db()
    app = web.Application()
    app.router.add_get("/", handle_webapp_index)
    app.router.add_get("/api/settings", handle_get_settings)
    app.router.add_post("/api/settings", handle_post_settings)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", WEB_PORT)
    await site.start()

    print(f"Бот и веб-панель запущены! Кошелек: {fragment.address}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
