import logging
from datetime import datetime
from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import StatesGroup, State
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from loader import dp, bot
from config import (
    CHIEF_ADMIN_IDS,
    SCHEDULE_CHANNEL_ID,
    ALLOWED_CONTENT_TYPES,
    RULES_LINK,
    contains_profanity,
)
from database.db import Database
from keyboards.admin_kb import get_admin_main_kb
from handlers.proposal_handlers import PROPOSAL_BUTTON, MY_PROPOSALS_BUTTON, EVENTS_BUTTON, get_user_kb
from utils.newyear import NY_BANNER, NY_DIVIDER, NY_FOOTER

logger = logging.getLogger(__name__)


# ---------------- состояния для ответа пользователю ----------------

class ReplyStates(StatesGroup):
    waiting_reply = State()               # админ пишет ответ пользователю
    waiting_reply_from_user = State()     # пользователь пишет ответ администратору


def _get_db(message: types.Message) -> Database:
    return message.bot.db  # type: ignore


# ---------------- пользовательские хендлеры ----------------

@dp.message_handler(commands=['start'])
async def cmd_start(message: types.Message, state: FSMContext):
    db: Database = _get_db(message)

    # Регистрируем пользователя (просто убедимся, что он не заблокирован)
    if await db.is_blocked(message.from_user.id):
        block_info = await db.get_block_info(message.from_user.id)
        unblock_text = ""
        if block_info and block_info["block_type"] == "temporary" and block_info["auto_unblock_at"]:
            try:
                unblock_date = datetime.fromisoformat(block_info["auto_unblock_at"])
                unblock_text = f"\n\n⏰ Автоматическая разблокировка: {unblock_date.strftime('%d.%m.%Y %H:%M')}"
            except Exception:
                pass
        await message.answer(
            f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
            "🎄 <b>Вы временно заблокированы.</b>\n"
            "Вы не можете отправлять анонимные сообщения до истечения срока блокировки."
            f"{unblock_text}\n\n{NY_FOOTER}",
        )
        return

    # Сохраняем пользователя для рассылки
    await db.add_or_update_user(message.from_user.id, message.from_user.username)

    # Проверяем, принял ли пользователь правила. Если нет — показываем правила и кнопку «Я прочитал».
    if not await db.has_accepted_rules(message.from_user.id):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ Я прочитал", callback_data="rules_accept")]
            ]
        )
        await message.answer(
            f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
            "🎄 <b>Добро пожаловать в новогодний бот!</b>\n\n"
            "Перед началом работы обязательно прочтите правила:\n"
            f"{RULES_LINK}\n\n"
            "Нажмите кнопку «✅ Я прочитал», чтобы продолжить пользоваться ботом.\n\n"
            f"{NY_FOOTER}",
            reply_markup=kb,
        )
        return

    is_chief = message.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(message.from_user.id)

    if is_admin:
        # Админу сразу показываем админ-панель
        role = "Главный администратор" if is_chief else "Младший администратор"
        await message.answer(
            f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
            f"🎅 <b>Добро пожаловать, администратор!</b>\nВаша роль: {role}\n\n"
            f"{NY_FOOTER}",
            reply_markup=get_admin_main_kb(is_chief=is_chief),
        )
    else:
        was_blocked = await db.is_previously_blocked(message.from_user.id)
        prefix = "⚠️ <b>Вы ранее были заблокированы.</b>\n\n" if was_blocked else ""
        await message.answer(
            f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
            f"{prefix}🎄 <b>Добро пожаловать!</b>\n\n"
            "Отправьте анонимное сообщение (текст, фото или видео). "
            "Оно будет передано администраторам без вашего имени и ника.\n\n"
            f"Также можно отправить анонимное предложение президенту ({PROPOSAL_BUTTON}) "
            "или посмотреть школьные мероприятия 👇\n\n"
            f"{NY_FOOTER}",
            reply_markup=get_user_kb(),
        )


@dp.callback_query_handler(lambda c: c.data == "rules_accept")
async def rules_accept_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    await db.accept_rules(call.from_user.id)
    await call.answer("✅ Правила приняты")

    await bot.edit_message_text(
        "✅ Вы приняли правила. Теперь вы можете отправлять анонимные сообщения.",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
    )
    await call.message.answer(
        f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
        "🎄 <b>Добро пожаловать!</b>\n\n"
        "Отправьте анонимное сообщение (текст, фото или видео). "
        "Оно будет передано администраторам без вашего имени и ника.\n\n"
        f"Также доступна кнопка «{PROPOSAL_BUTTON}» 👇\n\n"
        f"{NY_FOOTER}",
        reply_markup=get_user_kb(),
    )


ADMIN_BUTTONS = {
    "👥 Младшие админы",
    "🚫 Заблокированные",
    "📅 Отправить расписание",
    "🔙 Назад",
    "🔐 Админ-панель",
}
USER_MENU_BUTTONS = {PROPOSAL_BUTTON, MY_PROPOSALS_BUTTON, EVENTS_BUTTON}


# ---------------- кнопка «Назад» (исправление бага) ----------------

@dp.message_handler(lambda m: m.text == "🔙 Назад")
async def admin_back_button(message: types.Message):
    db: Database = _get_db(message)
    is_chief = message.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(message.from_user.id)

    if not is_admin:
        return

    role = "Главный администратор" if is_chief else "Младший администратор"
    await message.answer(
        f"🎄❄️ <b>Новогодняя админ-панель</b>\nРоль: {role}",
        reply_markup=get_admin_main_kb(is_chief=is_chief),
    )


# ---------------- кнопка «🔐 Админ-панель» (reply-кнопка) ----------------

@dp.message_handler(lambda m: m.text == "🔐 Админ-панель")
async def admin_panel_button(message: types.Message):
    db: Database = _get_db(message)
    is_chief = message.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(message.from_user.id)

    if not is_admin:
        return

    role = "Главный администратор" if is_chief else "Младший администратор"
    await message.answer(
        f"🎄❄️ <b>Новогодняя админ-панель</b>\nРоль: {role}",
        reply_markup=get_admin_main_kb(is_chief=is_chief),
    )


# ---------------- школьные мероприятия (обычные пользователи) ----------------

@dp.message_handler(lambda m: m.text == "🏫 Школьные мероприятия")
async def school_events_button(message: types.Message):
    db: Database = _get_db(message)

    if await db.is_blocked(message.from_user.id):
        return

    if not await db.has_accepted_rules(message.from_user.id):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="✅ Я прочитал", callback_data="rules_accept")]]
        )
        await message.answer(
            "⚠️ Перед началом работы обязательно прочтите правила:\n"
            f"{RULES_LINK}\n\n"
            "Нажмите кнопку «✅ Я прочитал», чтобы продолжить пользоваться ботом.",
            reply_markup=kb,
        )
        return

    events = await db.get_active_school_events()
    if not events:
        await message.answer(
            f"🎄❄️ Сейчас нет запланированных школьных мероприятий.\n\n{NY_FOOTER}",
            reply_markup=get_user_kb(),
        )
        return

    kb_buttons = []
    for e in events:
        kb_buttons.append([
            InlineKeyboardButton(
                text=f"📅 {e['title']}",
                callback_data=f"view_event:{e['id']}",
            )
        ])
    kb_buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="school_events_back")])

    kb = InlineKeyboardMarkup(inline_keyboard=kb_buttons)
    await message.answer(
        "📅 <b>Выберите школьное мероприятие:</b>\n\n"
        f"Не забудьте про кнопку «{PROPOSAL_BUTTON}» в меню 👇",
        reply_markup=kb,
    )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("view_event:"))
async def view_school_event_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    event_id = int(call.data.split(":")[1])

    async with db._connect() as conn:
        async with conn.execute(
            "SELECT * FROM school_events WHERE id = ? AND is_active = 1", (event_id,)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        await call.answer("Мероприятие не найдено", show_alert=True)
        return

    event = dict(row)

    text = (
        f"📅 <b>{event['title']}</b>\n\n"
        f"📆 Дата: <b>{event['event_date']}</b>\n"
        f"📝 Описание: {event['description'] or '—'}"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад к списку", callback_data="school_events_list")]]
    )

    if event["photo_id"]:
        await bot.send_photo(
            call.from_user.id,
            event["photo_id"],
            caption=text,
            reply_markup=kb,
        )
    else:
        await bot.send_message(
            call.from_user.id,
            text,
            reply_markup=kb,
        )
    await call.answer()


@dp.callback_query_handler(lambda c: c.data == "school_events_list")
async def school_events_list_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    events = await db.get_active_school_events()
    if not events:
        await call.message.edit_text("📅 Сейчас нет запланированных школьных мероприятий.")
        await call.answer()
        return

    kb_buttons = []
    for e in events:
        kb_buttons.append([
            InlineKeyboardButton(
                text=f"📅 {e['title']}",
                callback_data=f"view_event:{e['id']}",
            )
        ])
    kb_buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="school_events_back")])

    kb = InlineKeyboardMarkup(inline_keyboard=kb_buttons)
    await call.message.edit_text(
        "📅 <b>Выберите школьное мероприятие:</b>",
        reply_markup=kb,
    )
    await call.answer()


@dp.callback_query_handler(lambda c: c.data == "school_events_back")
async def school_events_back_cb(call: types.CallbackQuery):
    await call.message.delete()
    await call.answer()


@dp.message_handler(content_types=['text', 'photo', 'video'])
async def anonymous_message(message: types.Message):
    db: Database = _get_db(message)

    # Не обрабатываем как анонимное сообщение, если пользователь в состоянии ответа админу
    state = dp.current_state(chat=message.from_user.id, user=message.from_user.id)
    current_state = await state.get_state()
    if current_state in (
        ReplyStates.waiting_reply_from_user.state,
        ReplyStates.waiting_reply.state,
    ):
        return

    # Если это кнопка меню — не обрабатываем как анонимное сообщение
    if message.content_type == "text" and (
        message.text in ADMIN_BUTTONS or message.text in USER_MENU_BUTTONS
    ):
        return

    if await db.is_blocked(message.from_user.id):
        return  # заблокирован — игнорируем молча

    is_chief = message.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(message.from_user.id)
    is_junior_admin = bool(is_admin and not is_chief)

    # Сохраняем пользователя для рассылки
    await db.add_or_update_user(message.from_user.id, message.from_user.username)

    # Анти-спам: не более 3 сообщений в минуту
    if not await db.can_send_message(message.from_user.id):
        await message.answer(
            "⚠️ Вы отправляете сообщения слишком часто. "
            "Пожалуйста, подождите перед следующим сообщением."
        )
        return

    # Технические работы: блокируем анонки для не-админов
    if await db.get_maintenance_mode() and not is_admin:
        await message.answer(
            "⚠️ Бот находится на технических работах. "
            "Попробуйте написать позже."
        )
        return

    # Проверяем, принял ли пользователь правила. Если нет — показываем кнопку «Я прочитал».
    if not await db.has_accepted_rules(message.from_user.id):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ Я прочитал", callback_data="rules_accept")]
            ]
        )
        await message.answer(
            "⚠️ Перед началом работы обязательно прочтите правила:\n"
            f"{RULES_LINK}\n\n"
            "Нажмите кнопку «✅ Я прочитал», чтобы продолжить пользоваться ботом.",
            reply_markup=kb,
        )
        return

    # Определяем тип контента и текст
    if message.content_type == "text":
        msg_type = "text"
        file_id = None
        text = message.text or ""
    elif message.content_type == "photo":
        msg_type = "photo"
        file_id = message.photo[-1].file_id
        text = message.caption or ""
    elif message.content_type == "video":
        msg_type = "video"
        file_id = message.video.file_id
        text = message.caption or ""
    else:
        await message.answer("❌ Поддерживаются только текст, фото и видео.")
        return

    # Записываем сообщение для анти-спама
    await db.record_message(message.from_user.id)

    # Фильтр нецензурной лексики
    bad_word = contains_profanity(text or "")

    if bad_word and not is_chief:
        # Сохраняем сообщение с пометкой о запретном слове
        msg_id = await db.add_anonymous_message(
            user_id=message.from_user.id,
            message_type=msg_type,
            file_id=file_id,
            text=text if text else None,
            filtered_word=bad_word,
        )

        # Уведомляем пользователя
        await message.answer(
            f"❌ Ваше сообщение не будет допущено к публикации.\n"
            f"Причина: обнаружено запрещённое слово *{bad_word}*."
        )

        # Рассылаем младшим админам (и chief тоже для информирования)
        admins = await db.get_admins()
        for admin in admins:
            if admin["role"] not in ("junior", "chief"):
                continue
            try:
                admin_text = (
                    f"⚠️ Анонимное сообщение #{msg_id} не прошло фильтр мата.\n"
                    f"Запрещённое слово: *{bad_word}*\n\n"
                )
                if text:
                    admin_text += f"📝 Текст:\n{text}\n\n"
                else:
                    admin_text += f"📎 Медиафайл (без текста)\n\n"
                admin_text += "❌ Публиковать в канал запрещено."

                if msg_type == "photo":
                    await bot.send_photo(admin["user_id"], file_id, caption=admin_text)
                elif msg_type == "video":
                    await bot.send_video(admin["user_id"], file_id, caption=admin_text)
                else:
                    await bot.send_message(admin["user_id"], admin_text)
            except Exception:
                logger.exception("Не удалось отправить сообщение с матом админу %s", admin["user_id"])

        return

    # Для chief не фильтруем мат
    if is_chief:
        bad_word = None

    # Сохраняем в БД (отмечаем слово, вызвавшее срабатывание фильтра, если такое есть)
    msg_id = await db.add_anonymous_message(
        user_id=message.from_user.id,
        message_type=msg_type,
        file_id=file_id,
        text=text if text else None,
        filtered_word=bad_word,
    )

    # Проверяем, был ли пользователь ранее заблокирован (для префикса в чате админам)
    was_blocked = await db.is_previously_blocked(message.from_user.id)
    prefix_text = ""
    if was_blocked:
        prefix_text = "⚠️ Пользователь ранее был заблокирован\n\n"

    # Кнопки для админов — кнопка в канал выделена крупно
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🚫 Заблокировать пользователя", callback_data=f"block_user:{msg_id}"),
            ],
            [
                InlineKeyboardButton(text="📤 ВЫСЛАТЬ В КАНАЛ", callback_data=f"forward_channel:{msg_id}"),
            ],
            [
                InlineKeyboardButton(text="🗑 Удалить сообщение", callback_data=f"delete_message:{msg_id}"),
                InlineKeyboardButton(text="✉️ Ответить пользователю", callback_data=f"reply_user:{msg_id}"),
            ]
        ]
    )

    header = prefix_text + f"📨 Анонимное сообщение #{msg_id}\n\n"
    if text:
        header += f"📝 Текст:\n{text}\n\n"
    else:
        header += f"📎 Медиафайл (без текста)\n\n"

    if bad_word:
        # Предупреждение о запрещённых словах
        profanity_note = f"⚠️ Внимание: сообщение содержит запрещённые слова: *{bad_word}*\n❌ Публиковать в канал запрещено.\n\n"

        # Рассылаем всем админам: chief получает полное сообщение с предупреждением,
        # junior — уведомление о блокировке публикации
        admins = await db.get_admins()
        for admin in admins:
            try:
                if admin["role"] == "chief":
                    chief_header = profanity_note + header
                    if msg_type == "photo":
                        await bot.send_photo(admin["user_id"], file_id, caption=chief_header)
                    elif msg_type == "video":
                        await bot.send_video(admin["user_id"], file_id, caption=chief_header)
                    else:
                        await bot.send_message(admin["user_id"], chief_header)
                else:
                    await bot.send_message(
                        admin["user_id"],
                        f"❌ Анонимное сообщение #{msg_id} не допущено фильтром из-за слова: *{bad_word}*.\n"
                        f"Публиковать в канал запрещено.",
                    )
            except Exception:
                logger.exception("Не удалось отправить сообщение админу %s", admin["user_id"])

        if is_junior_admin:
            await message.answer(
                f"❌ Сообщение не допущено фильтром из-за слова: *{bad_word}*.\n"
                f"Публиковать в канал запрещено."
            )
        else:
            await message.answer(
                "✅ Сообщение с предупреждением передано главным администраторам."
            )
        return

    # Обычная рассылка всем админам (мат не найден)
    await message.answer(
        "✅ Анонимное сообщение отправлено администраторам. ❄️\n"
        f"{NY_FOOTER}"
    )

    admins = await db.get_admins()
    for admin in admins:
        try:
            if msg_type == "photo":
                await bot.send_photo(admin["user_id"], file_id, caption=header, reply_markup=kb)
            elif msg_type == "video":
                await bot.send_video(admin["user_id"], file_id, caption=header, reply_markup=kb)
            else:
                await bot.send_message(admin["user_id"], header, reply_markup=kb)
        except Exception:
            logger.exception("Не удалось отправить сообщение админу %s", admin["user_id"])


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("block_user:"))
async def block_user_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    is_chief = call.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(call.from_user.id)

    if not is_admin:
        await call.answer("⛔ Только для администраторов", show_alert=True)
        return

    message_id = int(call.data.split(":")[1])

    # Получаем инфо о сообщении, чтобы узнать user_id
    async with db._connect() as conn:
        async with conn.execute(
            "SELECT user_id, text, file_id FROM anonymous_messages WHERE id = ?", (message_id,)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        await call.answer("Сообщение не найдено", show_alert=True)
        return

    user_id = row["user_id"]

    # Система предупреждений: каждое предупреждение = блокировка на 1 неделю.
    # После 3-го предупреждения — бессрочная блокировка.
    warnings = await db.add_warning(user_id)

    if warnings >= 3:
        # Бессрочная блокировка после 3-го предупреждения
        await db.block_user(
            user_id, blocked_by=call.from_user.id,
            reason="Повторные нарушения правил (3 предупреждения)", block_type="permanent"
        )
        await db.mark_message_blocked(message_id)

        # Уведомляем пользователя о бессрочной блокировке
        try:
            await bot.send_message(
                user_id,
                "⛔ <b>Вы заблокированы бессрочно</b> за повторные нарушения правил бота.\n"
                "Обратитесь к главному администратору для разблокировки.",
            )
        except Exception:
            logger.exception("Не удалось уведомить пользователя %s о блокировке", user_id)

        await call.answer("✅ Пользователь заблокирован бессрочно")
        await bot.edit_message_text(
            call.message.text + "\n\n🚫 Пользователь заблокирован бессрочно (3 предупреждения).",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=None,
        )
    else:
        # Временная блокировка на 1 неделю за каждое предупреждение
        await db.block_user(
            user_id, blocked_by=call.from_user.id,
            reason=f"Предупреждение #{warnings}", block_type="temporary"
        )
        await db.mark_message_blocked(message_id)

        # Уведомляем пользователя о блокировке на неделю
        try:
            await bot.send_message(
                user_id,
                f"⚠️ <b>Вам выдано предупреждение #{warnings}</b> за нарушение правил.\n"
                f"Вы заблокированы на 1 неделю.\n"
                f"После истечения срока вы сможете снова пользоваться ботом.",
            )
        except Exception:
            logger.exception("Не удалось уведомить пользователя %s о блокировке", user_id)

        await call.answer(f"⚠️ Выдано предупреждение #{warnings}. Пользователь заблокирован на 1 неделю.")
        await bot.edit_message_text(
            call.message.text + f"\n\n⚠️ Предупреждение #{warnings}. Пользователь заблокирован на 1 неделю.",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=None,
        )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("forward_channel:"))
async def forward_channel_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    is_chief = call.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(call.from_user.id)

    if not is_admin:
        await call.answer("⛔ Только для администраторов", show_alert=True)
        return

    message_id = int(call.data.split(":")[1])

    # Получаем инфо о сообщении
    async with db._connect() as conn:
        async with conn.execute(
            "SELECT user_id, message_type, file_id, text, filtered_word FROM anonymous_messages WHERE id = ?", (message_id,)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        await call.answer("Сообщение не найдено", show_alert=True)
        return

    msg_type = row["message_type"]
    file_id = row["file_id"]
    text = row["text"] or ""
    user_id = row["user_id"]
    filtered_word = row["filtered_word"]

    # Проверяем, не содержит ли сообщение запрещённые слова
    if filtered_word:
        await call.answer(
            f"❌ Это сообщение содержит запрещённое слово (*{filtered_word}*) и не может быть опубликовано в канале.",
            show_alert=True,
        )
        return

    # Проверяем, не отправляли ли уже это сообщение в канал
    if await db.is_message_forwarded(message_id):
        await call.answer("❌ Это сообщение уже было отправлено в канал.", show_alert=True)
        return

    # Проверяем, не удалено ли сообщение
    if await db.is_message_deleted(message_id):
        await call.answer("❌ Это сообщение было удалено администратором.", show_alert=True)
        return

    if not SCHEDULE_CHANNEL_ID:
        logger.error("SCHEDULE_CHANNEL_ID не задан в переменных окружения")
        await call.answer(
            "❌ Канал для рассылки не настроен. Обратитесь к главному администратору.",
            show_alert=True,
        )
        return

    try:
        # Только чистый текст анонки, без префиксов
        caption = text if text else ""

        if msg_type == "photo":
            await bot.send_photo(SCHEDULE_CHANNEL_ID, file_id, caption=caption)
        elif msg_type == "video":
            await bot.send_video(SCHEDULE_CHANNEL_ID, file_id, caption=caption)
        else:
            await bot.send_message(SCHEDULE_CHANNEL_ID, caption)

        await call.answer("✅ Отправлено в канал")
        await db.mark_message_forwarded(message_id)
        await bot.edit_message_text(
            call.message.text + "\n\n📤 Выслано в канал.",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=None,
        )

        # Уведомляем главных админов, кто из мл. админов отправил сообщение в канал
        for chief_id in CHIEF_ADMIN_IDS:
            try:
                await bot.send_message(
                    chief_id,
                    f"📤 Анонимное сообщение #{msg_id} отправлено в канал "
                    f"младшим администратором @{call.from_user.username or 'без ника'} "
                    f"(ID: <code>{call.from_user.id}</code>).",
                )
            except Exception:
                logger.exception("Не удалось уведомить chief %s о отправке в канал", chief_id)
    except Exception as e:
        logger.exception("Не удалось отправить в канал: %s", e)
        await call.answer(
            f"❌ Ошибка отправки: {e}\nПроверьте права бота в канале.",
            show_alert=True,
        )


# ---------------- удаление анонимного сообщения (не блокирует пользователя) ----------------

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("delete_message:"))
async def delete_message_cb(call: types.CallbackQuery):
    db: Database = call.bot.db  # type: ignore

    is_chief = call.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(call.from_user.id)

    if not is_admin:
        await call.answer("⛔ Только для администраторов", show_alert=True)
        return

    message_id = int(call.data.split(":")[1])

    if await db.is_message_deleted(message_id):
        await call.answer("Сообщение уже удалено.", show_alert=True)
        return

    await db.mark_message_deleted(message_id)

    await call.answer("✅ Сообщение удалено.")
    await bot.edit_message_text(
        call.message.text + "\n\n🗑 Сообщение удалено администратором.",
        chat_id=call.message.chat.id,
        message_id=call.message.message_id,
        reply_markup=None,
    )


# ---------------- ответ пользователю на анонимное сообщение ----------------

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("reply_user:"))
async def reply_user_cb(call: types.CallbackQuery, state: FSMContext):
    db: Database = call.bot.db  # type: ignore

    is_chief = call.from_user.id in CHIEF_ADMIN_IDS
    is_admin = is_chief or await db.is_admin(call.from_user.id)

    if not is_admin:
        await call.answer("⛔ Только для администраторов", show_alert=True)
        return

    message_id = int(call.data.split(":")[1])

    # Узнаём user_id оригинального автора
    async with db._connect() as conn:
        async with conn.execute(
            "SELECT user_id FROM anonymous_messages WHERE id = ?", (message_id,)
        ) as cur:
            row = await cur.fetchone()
    if not row:
        await call.answer("Сообщение не найдено", show_alert=True)
        return

    target_user_id = row["user_id"]

    await state.set_state(ReplyStates.waiting_reply)
    await state.update_data(
        target_user_id=target_user_id,
        admin_id=call.from_user.id,
        original_anon_id=message_id,
    )

    await call.message.answer(
        f"🎅 Введите текст ответа пользователю ID <code>{target_user_id}</code>:\n\n"
        "Напишите сообщение, и оно будет передано ему от имени администратора."
    )
    await call.answer()


@dp.message_handler(state=ReplyStates.waiting_reply)
async def send_reply(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")
    original_anon_id = data.get("original_anon_id")
    admin_id = data.get("admin_id")
    await state.finish()

    if not target_user_id:
        await message.answer("❌ Ошибка: не определен получатель.")
        return

    try:
        # Отправляем ответ пользователю с кнопкой для ответа администратору
        reply_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(
                    text="✉️ Ответить администратору",
                    callback_data=f"user_reply_start:{original_anon_id}"
                )]
            ]
        )
        await bot.send_message(
            target_user_id,
            f"📨 <b>Ответ от администратора</b> на ваше анонимное сообщение #{original_anon_id or '?'}\n\n"
            f"{message.text}",
            reply_markup=reply_kb,
        )

        await message.answer("✅ Ответ отправлен пользователю.")
    except Exception:
        logger.exception("Не удалось отправить ответ пользователю %s", target_user_id)
        await message.answer("❌ Не удалось отправить ответ пользователю.")


# ---------------- пользователь отвечает администратору ----------------

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("user_reply_start:"))
async def user_reply_start_cb(call: types.CallbackQuery, state: FSMContext):
    original_anon_id = int(call.data.split(":")[1])

    await state.set_state(ReplyStates.waiting_reply_from_user)
    await state.update_data(
        original_anon_id=original_anon_id,
    )

    await call.message.answer(
        "🎅 Введите ваш ответ администратору:\n\n"
        "Сообщение будет передано анонимно (ваше имя не будет раскрыто)."
    )
    await call.answer()


@dp.message_handler(state=ReplyStates.waiting_reply_from_user)
async def user_reply_to_admin(message: types.Message, state: FSMContext):
    if message.content_type != "text":
        await message.answer("Пожалуйста, отправьте текстовый ответ.")
        return

    data = await state.get_data()
    original_anon_id = data.get("original_anon_id")
    await state.finish()

    if not original_anon_id:
        await message.answer("❌ Ошибка: не определено исходное сообщение.")
        return

    # Узнаём, какой админ отвечал на это анонимное сообщение последним.
    # Для простоты отправляем всем админам (chief + junior), чтобы любой мог продолжить диалог.
    admins = await db.get_admins()
    if not admins:
        await message.answer("❌ Администраторы не найдены.")
        return

    # Находим админа, который ursprünglichen отвечал (если есть запись в estado, но мы её сбросили).
    # Просто отправляем всем админам с кнопкой для продолжения.
    admin_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text="✉️ Ответить пользователю",
                callback_data=f"reply_user:{original_anon_id}"
            )]
        ]
    )

    sent_any = False
    for admin in admins:
        try:
            await bot.send_message(
                admin["user_id"],
                f"📨 <b>Ответ от пользователя</b> на анонимное сообщение #{original_anon_id}\n\n"
                f"{message.text}",
                reply_markup=admin_kb,
            )
            sent_any = True
        except Exception:
            logger.exception("Не удалось отправить ответ пользователю админу %s", admin["user_id"])

    if sent_any:
        await message.answer("✅ Ваш ответ отправлен администратору.")
    else:
        await message.answer("❌ Не удалось отправить ответ администратору.")
