import sqlite3
from datetime import datetime, date
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ==================== НАСТРОЙКИ ====================
BOT_TOKEN = "9218403421:AAFkWM45z1qFwB2swcb9lV2_klJWuehvdFA"
ADMIN_CODE = "2988749987"
DB_FILE = "bookings.db"
TRAINING_HOURS = ["12:00", "14:00", "16:00", "20:00"]
MAX_PER_HOUR = 10

# ==================== БАЗА ДАННЫХ ====================
def db():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS bookings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            phone TEXT,
            date TEXT NOT NULL,        -- DD.MM.YYYY
            time TEXT NOT NULL,        -- HH:MM
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS blocked_slots (
            date TEXT NOT NULL,
            time TEXT NOT NULL,
            PRIMARY KEY (date, time)
        );
        CREATE INDEX IF NOT EXISTS idx_bookings_date ON bookings(date);
        CREATE INDEX IF NOT EXISTS idx_bookings_chat ON bookings(chat_id);
        """)

def cleanup_old_bookings():
    """Удаляем записи за месяцы, предшествующие текущему."""
    today = date.today()
    first_of_month = today.replace(day=1)
    with db() as conn:
        rows = conn.execute("SELECT id, date FROM bookings").fetchall()
        to_delete = []
        for r in rows:
            try:
                d = datetime.strptime(r["date"], "%d.%m.%Y").date()
            except ValueError:
                continue
            if d < first_of_month:
                to_delete.append(r["id"])
        if to_delete:
            conn.executemany("DELETE FROM bookings WHERE id = ?",
                             [(i,) for i in to_delete])
        # также чистим blocked_slots за прошлые месяцы
        brows = conn.execute("SELECT date, time FROM blocked_slots").fetchall()
        bdel = []
        for r in brows:
            try:
                d = datetime.strptime(r["date"], "%d.%m.%Y").date()
            except ValueError:
                continue
            if d < first_of_month:
                bdel.append((r["date"], r["time"]))
        if bdel:
            conn.executemany("DELETE FROM blocked_slots WHERE date=? AND time=?", bdel)
    return len(to_delete)

def count_bookings(date_str: str, hour: str) -> int:
    with db() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE date=? AND time=?",
            (date_str, hour),
        ).fetchone()[0]

def is_blocked(date_str: str, hour: str) -> bool:
    with db() as conn:
        return conn.execute(
            "SELECT 1 FROM blocked_slots WHERE date=? AND time=?",
            (date_str, hour),
        ).fetchone() is not None

def get_user_bookings(chat_id: int):
    with db() as conn:
        return conn.execute(
            "SELECT * FROM bookings WHERE chat_id=? ORDER BY date, time",
            (chat_id,),
        ).fetchall()

def get_bookings_for_date(date_str: str):
    with db() as conn:
        return conn.execute(
            "SELECT * FROM bookings WHERE date=? ORDER BY time, id",
            (date_str,),
        ).fetchall()

def get_all_bookings():
    with db() as conn:
        return conn.execute(
            "SELECT * FROM bookings ORDER BY date, time, id"
        ).fetchall()

def get_blocked_for_date(date_str: str):
    with db() as conn:
        return conn.execute(
            "SELECT time FROM blocked_slots WHERE date=?", (date_str,)
        ).fetchall()

# ==================== СОСТОЯНИЕ ====================
admin_ids: set[int] = set()

# ==================== КЛАВИАТУРЫ ====================
def main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            ["📝 Записаться", "❌ Мои записи"],
            ["🔐 Войти как администратор"],
        ],
        resize_keyboard=True,
    )

def admin_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            ["📋 Все записи", "📅 Записи по дате"],
            ["🚫 Управление слотами"],
            ["🚪 Выйти из режима администратора"],
        ],
        resize_keyboard=True,
    )

def contact_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton("📞 Поделиться контактом", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )

def hours_keyboard(date_str: str, *, as_admin: bool = False) -> ReplyKeyboardMarkup:
    """Клиентская клавиатура: только доступные слоты (не заблокированные и не переполненные)."""
    rows = []
    for h in TRAINING_HOURS:
        if is_blocked(date_str, h):
            if as_admin:
                rows.append([KeyboardButton(f"🔓 Разблокировать {h}")])
            continue
        cnt = count_bookings(date_str, h)
        if cnt >= MAX_PER_HOUR:
            if as_admin:
                rows.append([KeyboardButton(f"🔒 Заблокировать {h}")])
            continue
        rows.append([KeyboardButton(f"🕐 {h} ({MAX_PER_HOUR - cnt} мест)")])
    rows.append([KeyboardButton("🔙 На главную")])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


# ==================== ВСПОМОГАТЕЛЬНЫЕ ====================
async def notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str):
    for admin_id in list(admin_ids):
        try:
            await context.bot.send_message(admin_id, text, parse_mode="Markdown")
        except Exception:
            pass

def is_valid_date(text: str) -> bool:
    try:
        datetime.strptime(text, "%d.%m.%Y")
        return True
    except ValueError:
        return False

def future_date(text: str) -> bool:
    try:
        return datetime.strptime(text, "%d.%m.%Y").date() >= date.today()
    except ValueError:
        return False


# ==================== /start ====================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    admin_ids.discard(update.effective_chat.id)
    await update.message.reply_text(
        "👋 Добро пожаловать в фитнес-клуб *«Худей»*!\n\n"
        "Выберите действие на клавиатуре ниже 👇",
        reply_markup=main_keyboard(),
        parse_mode="Markdown",
    )


# ==================== КЛИЕНТ: ЗАПИСЬ ====================
async def start_booking(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    context.user_data["step"] = "name"
    await update.message.reply_text(
        "📝 Укажите ваши *имя и фамилию*:",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
    )

async def start_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("step") != "phone":
        return
    contact = update.message.contact
    if contact is None:
        await update.message.reply_text("Пожалуйста, нажмите кнопку «📞 Поделиться контактом».")
        return
    if contact.user_id != update.effective_chat.id:
        await update.message.reply_text("Пожалуйста, поделитесь именно своим контактом.")
        return
    phone = contact.phone_number
    context.user_data["phone"] = phone
    context.user_data["step"] = "time"
    await update.message.reply_text(
        f"🕐 Выберите время тренировки на *{context.user_data['date']}*:",
        parse_mode="Markdown",
        reply_markup=hours_keyboard(context.user_data["date"]),
    )


# ==================== КЛИЕНТ: МОИ ЗАПИСИ / ОТМЕНА ====================
async def my_bookings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    rows = get_user_bookings(chat_id)
    if not rows:
        await update.message.reply_text(
            "У вас пока нет записей.", reply_markup=main_keyboard()
        )
        return
    kb_rows = []
    for r in rows:
        label = f"❌ {r['date']} {r['time']} — {r['name']}"
        kb_rows.append([InlineKeyboardButton(label, callback_data=f"cancel:{r['id']}")])
    kb_rows.append([InlineKeyboardButton("🔙 Закрыть", callback_data="close")])
    await update.message.reply_text(
        "Ваши записи (нажмите, чтобы отменить):",
        reply_markup=InlineKeyboardMarkup(kb_rows),
    )

async def cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "close":
        await query.edit_message_text("Закрыто.")
        return
    booking_id = int(query.data.split(":")[1])
    chat_id = update.effective_chat.id
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM bookings WHERE id=? AND chat_id=?",
            (booking_id, chat_id),
        ).fetchone()
        if not row:
            await query.edit_message_text("Запись не найдена или уже отменена.")
            return
        conn.execute("DELETE FROM bookings WHERE id=?", (booking_id,))
    await query.edit_message_text(
        f"✅ Запись на {row['date']} в {row['time']} отменена."
    )
    await notify_admins(
        context,
        f"⚠️ *Клиент отменил запись*\n"
        f"👤 {row['name']}\n📅 {row['date']} в {row['time']}",
    )


# ==================== АДМИН: ВХОД/ВЫХОД ====================
async def admin_login(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    context.user_data["step"] = "admin_code"
    await update.message.reply_text(
        "🔐 Введите специальный код администратора:",
        reply_markup=ReplyKeyboardRemove(),
    )

async def admin_logout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_ids.discard(update.effective_chat.id)
    context.user_data.clear()
    await update.message.reply_text(
        "✅ Вы вышли из режима администратора.",
        reply_markup=main_keyboard(),
    )


# ==================== АДМИН: ПРОСМОТР ====================
async def admin_all_bookings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = get_all_bookings()
    if not rows:
        await update.message.reply_text("Записей нет.", reply_markup=admin_keyboard())
        return
    lines = ["📋 *Все записи:*\n"]
    for r in rows:
        lines.append(
            f"• {r['date']} {r['time']} — {r['name']} ({r['phone'] or '—'})"
        )
    # Telegram лимит 4096 символов
    text = "\n".join(lines)
    for i in range(0, len(text), 4000):
        await update.message.reply_text(
            text[i:i+4000], parse_mode="Markdown", reply_markup=admin_keyboard()
        )

async def admin_by_date(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    context.user_data["step"] = "admin_view_date"
    await update.message.reply_text(
        "📅 Введите дату в формате ДД.ММ.ГГГГ:",
        reply_markup=ReplyKeyboardRemove(),
    )


# ==================== АДМИН: УПРАВЛЕНИЕ СЛОТАМИ ====================
async def admin_slots(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    context.user_data["step"] = "admin_slots_date"
    await update.message.reply_text(
        "📅 Введите дату, чтобы управлять слотами (ДД.ММ.ГГГГ):",
        reply_markup=ReplyKeyboardRemove(),
    )

async def admin_slots_show(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str):
    context.user_data["slots_date"] = date_str
    context.user_data["step"] = "admin_slots_time"
    kb = hours_keyboard(date_str, as_admin=True)
    await update.message.reply_text(
        f"Управление слотами на *{date_str}*.\n"
        "Нажмите слот, чтобы заблокировать/разблокировать:",
        parse_mode="Markdown",
        reply_markup=kb,
    )


# ==================== ОБРАБОТКА ШАГОВ ====================
async def handle_steps(update: Update, context: ContextTypes.DEFAULT_TYPE):
    step = context.user_data.get("step")
    if not step:
        return
    text = update.message.text.strip() if update.message.text else ""
    chat_id = update.effective_chat.id

    # --- Код админа ---
    if step == "admin_code":
        if text == ADMIN_CODE:
            admin_ids.add(chat_id)
            context.user_data.clear()
            await update.message.reply_text(
                "✅ Добро пожаловать в панель администратора!",
                reply_markup=admin_keyboard(),
            )
        else:
            context.user_data.clear()
            await update.message.reply_text(
                "❌ Неверный код.", reply_markup=main_keyboard()
            )
        return

    # --- Имя ---
    if step == "name":
        if len(text) < 3:
            await update.message.reply_text("Введите имя и фамилию (≥3 символов).")
            return
        context.user_data["name"] = text
        context.user_data["step"] = "date"
        await update.message.reply_text(
            "📅 Укажите дату тренировки в формате *ДД.ММ.ГГГГ*:",
            parse_mode="Markdown",
        )
        return

    # --- Дата ---
    if step == "date":
        if not is_valid_date(text):
            await update.message.reply_text("❌ Неверный формат. ДД.ММ.ГГГГ")
            return
        if not future_date(text):
            await update.message.reply_text("⚠️ Дата в прошлом.")
            return
        context.user_data["date"] = text
        context.user_data["step"] = "phone"
        await update.message.reply_text(
            "📞 Поделитесь своим контактом, нажав кнопку ниже:",
            reply_markup=contact_keyboard(),
        )
        return

    # --- Телефон (текстом не принимаем — только кнопка) ---
    if step == "phone":
        await update.message.reply_text(
            "Пожалуйста, нажмите кнопку «📞 Поделиться контактом».",
            reply_markup=contact_keyboard(),
        )
        return

    # --- Время ---
    if step == "time":
        if text == "🔙 На главную":
            context.user_data.clear()
            await update.message.reply_text("Главное меню 👇", reply_markup=main_keyboard())
            return
        hour = next((h for h in TRAINING_HOURS if h in text), None)
        if not hour:
            await update.message.reply_text(
                "Выберите время кнопкой.",
                reply_markup=hours_keyboard(context.user_data["date"]),
            )
            return
        date_str = context.user_data["date"]

        # повторная проверка: слот не заблокирован и не переполнен
        if is_blocked(date_str, hour):
            await update.message.reply_text(
                "⚠️ Слот заблокирован администратором.",
                reply_markup=hours_keyboard(date_str),
            )
            return
        if count_bookings(date_str, hour) >= MAX_PER_HOUR:
            await update.message.reply_text(
                "⚠️ Слот уже заполнен.",
                reply_markup=hours_keyboard(date_str),
            )
            return

        record = (
            chat_id,
            context.user_data["name"],
            context.user_data["phone"],
            date_str,
            hour,
            datetime.now().strftime("%d.%m.%Y %H:%M"),
        )
        with db() as conn:
            conn.execute(
                "INSERT INTO bookings (chat_id,name,phone,date,time,created_at) "
                "VALUES (?,?,?,?,?,?)",
                record,
            )
        context.user_data.clear()

        await update.message.reply_text(
            f"✅ *Вы записаны!*\n\n"
            f"👤 {record[1]}\n📅 {date_str} в {hour}\n📞 {record[2]}\n\n"
            f"Ждём вас в клубе «Худей»! 💪",
            parse_mode="Markdown",
            reply_markup=main_keyboard(),
        )
        await notify_admins(
            context,
            f"🔔 *Новая запись!*\n\n👤 {record[1]}\n📞 {record[2]}\n"
            f"📅 {date_str} в {hour}\n🕓 {record[5]}",
        )
        return

    # --- Админ: просмотр по дате ---
    if step == "admin_view_date":
        if not is_valid_date(text):
            await update.message.reply_text("❌ Неверный формат.")
            return
        rows = get_bookings_for_date(text)
        if not rows:
            await update.message.reply_text("На эту дату записей нет.", reply_markup=admin_keyboard())
        else:
            lines = [f"📅 *{text}*\n"]
            for r in rows:
                lines.append(f"• {r['time']} — {r['name']} ({r['phone'] or '—'})")
            await update.message.reply_text(
                "\n".join(lines), parse_mode="Markdown", reply_markup=admin_keyboard()
            )
        context.user_data.clear()
        return

    # --- Админ: выбор даты для слотов ---
    if step == "admin_slots_date":
        if not is_valid_date(text):
            await update.message.reply_text("❌ Неверный формат.")
            return
        if not future_date(text):
            await update.message.reply_text("⚠️ Дата в прошлом.")
            return
        await admin_slots_show(update, context, text)
        return

    # --- Админ: нажатие на слот ---
    if step == "admin_slots_time":
        if text == "🔙 На главную":
            context.user_data.clear()
            await update.message.reply_text("Главное меню 👇", reply_markup=main_keyboard())
            return
        date_str = context.user_data.get("slots_date")
        hour = next((h for h in TRAINING_HOURS if h in text), None)
        if not date_str or not hour:
            await update.message.reply_text(
                "Выберите слот кнопкой.",
                reply_markup=hours_keyboard(date_str, as_admin=True) if date_str else admin_keyboard(),
            )
            return

        with db() as conn:
            if is_blocked(date_str, hour):
                conn.execute(
                    "DELETE FROM blocked_slots WHERE date=? AND time=?",
                    (date_str, hour),
                )
                await update.message.reply_text(f"✅ Слот {hour} разблокирован.")
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO blocked_slots (date,time) VALUES (?,?)",
                    (date_str, hour),
                )
                await update.message.reply_text(f"🚫 Слот {hour} заблокирован.")

        # обновить клавиатуру
        await update.message.reply_text(
            f"Обновлённые слоты на *{date_str}*:",
            parse_mode="Markdown",
            reply_markup=hours_keyboard(date_str, as_admin=True),
        )
        return


# ==================== РОУТЕР ====================
async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    is_admin = update.effective_chat.id in admin_ids

    if text == "📝 Записаться":
        await start_booking(update, context)
    elif text == "❌ Мои записи":
        await my_bookings(update, context)
    elif text == "🔐 Войти как администратор":
        await admin_login(update, context)
    elif text == "🔙 На главную":
        context.user_data.clear()
        await update.message.reply_text("Главное меню 👇", reply_markup=main_keyboard())
    elif text == "🚪 Выйти из режима администратора":
        await admin_logout(update, context)
    elif is_admin and text == "📋 Все записи":
        await admin_all_bookings(update, context)
    elif is_admin and text == "📅 Записи по дате":
        await admin_by_date(update, context)
    elif is_admin and text == "🚫 Управление слотами":
        await admin_slots(update, context)
    else:
        await handle_steps(update, context)


# ==================== ЗАПУСК ====================
def main():
    init_db()
    removed = cleanup_old_bookings()
    print(f"Бот запущен. Очищено старых записей: {removed}")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(MessageHandler(filters.CONTACT, start_contact))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))
    app.add_handler(CallbackQueryHandler(cancel_callback, pattern="^(cancel:|close)"))

    app.run_polling()


if __name__ == "__main__":
    main()