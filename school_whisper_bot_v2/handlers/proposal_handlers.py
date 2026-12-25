import html
import logging

from aiogram import types
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import StatesGroup, State
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
)

from loader import dp, bot
from config import CHIEF_ADMIN_IDS, RULES_LINK, contains_profanity
from database.db import Database
from utils.newyear import NY_BANNER, NY_DIVIDER, NY_FOOTER

logger = logging.getLogger(__name__)

PROPOSAL_BUTTON = "📜 Предложение президенту"
MY_PROPOSALS_BUTTON = "📋 Мои предложения"
EVENTS_BUTTON = "🏫 Школьные мероприятия"

MAX_PROPOSAL_LENGTH = 2000
MAX_RESPONSE_LENGTH = 1500  # с учётом заголовка влезает в лимит Telegram (4096 символов)

STATUS_LABELS = {
    "pending": "⏳ Ожидает решения",
    "moderation": "🔎 На модерации",
    "approved": "✅ Одобрено",
    "rejected": "❌ Отклонено",
    "filtered": "🚫 Отклонено фильтром мата",
}
ADMIN_STATUSES = ("approved", "rejected", "moderation")


class ProposalStates(StatesGroup):
    waiting_text = State()       # пользователь пишет предложение
    waiting_response = State()   # главный админ пишет ответ пользователю


def _esc(value: str) -> str:
    """Экранируем пользовательский текст для HTML parse_mode."""
    return html.escape(value or "", quote=False)


def _get_db(obj) -> Database:
    return obj.bot.db  # type: ignore


def get_user_kb() -> ReplyKeyboardMarkup:
    """Кнопка мероприятий остаётся первой и на всю ширину — длинные подписи не переносятся."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=EVENTS_BUTTON)],
            [KeyboardButton(text=PROPOSAL_BUTTON)],
            [KeyboardButton(text=MY_PROPOSALS_BUTTON)],
        ],
        resize_keyboard=True,
    )


def _decision_kb(proposal_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Одобрить", callback_data=f"proposal_decision:{proposal_id}:approved"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"proposal_decision:{proposal_id}:rejected"),
            ],
            [InlineKeyboardButton(text="🔎 На модерации", callback_data=f"proposal_decision:{proposal_id}:moderation")],
            [InlineKeyboardButton(text="✉️ Ответить пользователю", callback_data=f"proposal_reply:{proposal_id}")],
        ]
    )


def _cancel_kb(callback_data: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=callback_data)]]
    )


def _admin_notification(
    proposal_id: int,
    text: str,
    status: str = "pending",
    response: str | None = None,
    extra: str = "",
) -> str:
    lines = [
        f"🎄❄️ 📜 <b>Предложение президенту #{proposal_id}</b> (анонимно)",
        f"📌 Статус: {STATUS_LABELS.get(status, status)}",
        "",
        f"📝 Текст:\n{_esc(text)}",
    ]
    if response:
        lines += ["", f"💬 Ответ пользователю:\n{_esc(response)}"]
    if extra:
        lines += ["", extra]
    return "\n".join(lines)


def _user_status_text(
    proposal_id: int,
    status: str,
    response: str | None = None,
    header: str | None = None,
) -> str:
    lines = [header or f"🎄 <b>Ваше предложение #{proposal_id}</b>"]
    lines.append(f"📌 Статус: <b>{STATUS_LABELS.get(status, status)}</b>")
    if response:
        lines += ["", f"💬 <b>Ответ администратора:</b>\n{_esc(response)}"]
    lines += ["", NY_FOOTER]
    return "\n".join(lines)


async def _check_user_access(db: Database, user_id: int, answer) -> bool:
    """Общие проверки перед работой с предложением: блок, правила, тех. работы."""
    if await db.is_blocked(user_id):
        return False

    if not await db.has_accepted_rules(user_id):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="✅ Я прочитал", callback_data="rules_accept")]]
        )
        await answer(
            f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
            "⚠️ Перед началом работы обязательно прочтите правила:\n"
            f"{RULES_LINK}\n\n"
            "Нажмите кнопку «✅ Я прочитал», чтобы продолжить пользоваться ботом.\n\n"
            f"{NY_FOOTER}",
            reply_markup=kb,
        )
        return False

    is_admin = user_id in CHIEF_ADMIN_IDS or await db.is_admin(user_id)
    if await db.get_maintenance_mode() and not is_admin:
        await answer(
            "⚠️ Бот находится на технических работах. Попробуйте написать позже.\n\n"
            f"{NY_FOOTER}"
        )
        return False

    return True


@dp.message_handler(lambda m: m.text == PROPOSAL_BUTTON)
async def proposal_button(message: types.Message, state: FSMContext):
    db = _get_db(message)
    if not await _check_user_access(db, message.from_user.id, message.answer):
        return

    active = await db.get_active_proposal(message.from_user.id)
    if active:
        await message.answer(
            _user_status_text(
                active["id"],
                active["status"],
                active["admin_response"],
                header="⚠️ У вас уже есть предложение на рассмотрении:",
            )
            + "\n\nДождитесь решения главных администраторов.",
            reply_markup=get_user_kb(),
        )
        return

    await state.set_state(ProposalStates.waiting_text)
    await message.answer(
        f"{NY_BANNER}\n{NY_DIVIDER}\n\n"
        "🎄❄️ <b>Новогодняя почта президенту</b>\n\n"
        "Напишите ваше предложение, жалобу или замечание — всё передаётся "
        "<b>полностью анонимно</b> главным администраторам.\n\n"
        f"До {MAX_PROPOSAL_LENGTH} символов. Нажмите «❌ Отмена» ниже, чтобы выйти.\n\n"
        f"{NY_FOOTER}",
        reply_markup=_cancel_kb("proposal_cancel"),
    )


@dp.message_handler(lambda m: m.text == MY_PROPOSALS_BUTTON)
async def my_proposals_button(message: types.Message):
    db = _get_db(message)
    if await db.is_blocked(message.from_user.id):
        return

    proposals = await db.get_user_proposals(message.from_user.id, limit=10)
    if not proposals:
        await message.answer("📭 У вас пока нет предложений.", reply_markup=get_user_kb())
        return

    blocks = []
    for p in proposals:
        preview = p["text"].replace("\n", " ")
        if len(preview) > 180:
            preview = preview[:180] + "…"
        block = f"📜 <b>#{p['id']}</b> — {STATUS_LABELS.get(p['status'], p['status'])}\n📝 {_esc(preview)}"
        if p["admin_response"]:
            block += f"\n💬 <b>Ответ:</b> {_esc(p['admin_response'])}"
        blocks.append(block)

    await message.answer(
        "🎄 <b>Ваши предложения (последние 10):</b>\n\n" + "\n\n".join(blocks),
        reply_markup=get_user_kb(),
    )


@dp.message_handler(state=ProposalStates.waiting_text)
async def proposal_text(message: types.Message, state: FSMContext):
    db = _get_db(message)
    user_id = message.from_user.id

    if not await _check_user_access(db, user_id, message.answer):
        await state.finish()
        return

    if message.content_type != "text" or not message.text:
        await message.answer("📝 Пожалуйста, отправьте текстовое предложение.")
        return

    text = message.text.strip()
    if text.lower() in ("❌ отмена", "/cancel"):
        await state.finish()
        await message.answer("❌ Отправка предложения отменена.", reply_markup=get_user_kb())
        return

    if len(text) < 3:
        await message.answer("⚠️ Слишком короткое предложение — минимум 3 символа.")
        return
    if len(text) > MAX_PROPOSAL_LENGTH:
        await message.answer(f"⚠️ Слишком длинное предложение — максимум {MAX_PROPOSAL_LENGTH} символов.")
        return

    active = await db.get_active_proposal(user_id)
    if active:
        await state.finish()
        await message.answer(
            _user_status_text(
                active["id"],
                active["status"],
                active["admin_response"],
                header="⚠️ У вас уже есть предложение на рассмотрении:",
            ),
            reply_markup=get_user_kb(),
        )
        return

    # Та же фильтрация матов, что и для обычных анонимных сообщений
    bad_word = contains_profanity(text) if user_id not in CHIEF_ADMIN_IDS else None

    if bad_word:
        proposal_id = await db.add_proposal(
            user_id=user_id, text=text, status="filtered", filtered_word=bad_word
        )
        await state.finish()
        await message.answer(
            f"❌ Ваше предложение не принято фильтром.\n"
            f"Причина: обнаружено запрещённое слово *{_esc(bad_word)}*.\n\n"
            f"📌 Статус: <b>{STATUS_LABELS['filtered']}</b>\n\n"
            f"{NY_FOOTER}",
            reply_markup=get_user_kb(),
        )
        for chief_id in set(CHIEF_ADMIN_IDS):
            try:
                await bot.send_message(
                    chief_id,
                    f"⚠️ Предложение президенту #{proposal_id} не прошло фильтр мата (анонимно).\n"
                    f"Запрещённое слово: *{_esc(bad_word)}*\n\n"
                    f"📝 Текст:\n{_esc(text)}\n\n"
                    "❌ К рассмотрению не допускается.",
                    reply_markup=InlineKeyboardMarkup(
                        inline_keyboard=[[InlineKeyboardButton(
                            text="🚫 Заблокировать автора",
                            callback_data=f"proposal_block:{proposal_id}",
                        )]]
                    ),
                )
            except Exception:
                logger.exception("Не удалось уведомить chief %s о отфильтрованном предложении", chief_id)
        return

    proposal_id = await db.add_proposal(user_id=user_id, text=text)
    await state.finish()

    delivered = 0
    for chief_id in set(CHIEF_ADMIN_IDS):
        try:
            await bot.send_message(
                chief_id,
                _admin_notification(proposal_id, text),
                reply_markup=_decision_kb(proposal_id),
            )
            delivered += 1
        except Exception:
            logger.exception("Не удалось отправить предложение #%s chief %s", proposal_id, chief_id)

    if delivered:
        await message.answer(
            f"🎄✅ Ваше предложение #{proposal_id} анонимно отправлено главным администраторам.\n"
            f"📌 Статус: <b>{STATUS_LABELS['pending']}</b>\n\n"
            f"{NY_FOOTER}",
            reply_markup=get_user_kb(),
        )
    else:
        await message.answer(
            f"⚠️ Предложение #{proposal_id} сохранено, но не удалось уведомить администраторов.\n"
            "Пожалуйста, сообщите об этом администратору.",
            reply_markup=get_user_kb(),
        )


@dp.callback_query_handler(lambda c: c.data and c.data.startswith("proposal_"), state="*")
async def proposal_callback(call: types.CallbackQuery, state: FSMContext):
    db = _get_db(call)
    data = call.data or ""

    if data == "proposal_cancel":
        await state.finish()
        try:
            await bot.edit_message_text(
                "❌ Отправка предложения отменена.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=None,
            )
        except Exception:
            logger.exception("Не удалось отредактировать сообщение отмены")
        await call.answer()
        return

    if data == "proposal_cancel_reply":
        await state.finish()
        try:
            await bot.edit_message_text(
                "❌ Ответ отменён.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=None,
            )
        except Exception:
            logger.exception("Не удалось отредактировать сообщение отмены ответа")
        await call.answer()
        return

    if call.from_user.id not in CHIEF_ADMIN_IDS:
        await call.answer("⛔ Только для главного администратора", show_alert=True)
        return

    parts = data.split(":")
    action = parts[0]

    if action == "proposal_decision" and len(parts) == 3:
        try:
            proposal_id = int(parts[1])
        except ValueError:
            await call.answer("Некорректный номер предложения", show_alert=True)
            return
        new_status = parts[2]
        if new_status not in ADMIN_STATUSES:
            await call.answer("Неизвестный статус", show_alert=True)
            return

        proposal = await db.get_proposal(proposal_id)
        if not proposal:
            await call.answer("Предложение не найдено", show_alert=True)
            return
        if proposal["status"] == "filtered":
            await call.answer("Предложение отклонено фильтром мата", show_alert=True)
            return
        if proposal["status"] == new_status:
            await call.answer(f"Статус уже: {STATUS_LABELS[new_status]}")
            return

        await db.update_proposal_status(proposal_id, new_status, decided_by=call.from_user.id)
        updated = await db.get_proposal(proposal_id)

        try:
            await bot.edit_message_text(
                _admin_notification(
                    updated["id"], updated["text"], updated["status"], updated["admin_response"]
                ),
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=_decision_kb(proposal_id),
            )
        except Exception:
            logger.exception("Не удалось обновить сообщение предложения #%s", proposal_id)

        try:
            await bot.send_message(
                updated["user_id"],
                _user_status_text(updated["id"], updated["status"], updated["admin_response"]),
                reply_markup=get_user_kb(),
            )
        except Exception:
            logger.exception("Не удалось уведомить пользователя о статусе предложения #%s", proposal_id)

        await call.answer(f"✅ Статус: {STATUS_LABELS[new_status]}")
        return

    if action == "proposal_reply" and len(parts) == 2:
        try:
            proposal_id = int(parts[1])
        except ValueError:
            await call.answer("Некорректный номер предложения", show_alert=True)
            return

        proposal = await db.get_proposal(proposal_id)
        if not proposal:
            await call.answer("Предложение не найдено", show_alert=True)
            return
        if proposal["status"] == "filtered":
            await call.answer("Предложение отклонено фильтром мата", show_alert=True)
            return

        await state.set_state(ProposalStates.waiting_response)
        await state.update_data(proposal_id=proposal_id)
        await call.message.answer(
            f"✉️ Введите ответ анонимному автору предложения #{proposal_id}.\n\n"
            f"Ответ вместе с текущим статусом будет отправлен пользователю (до {MAX_RESPONSE_LENGTH} символов).",
            reply_markup=_cancel_kb("proposal_cancel_reply"),
        )
        await call.answer()
        return

    if action == "proposal_block" and len(parts) == 2:
        try:
            proposal_id = int(parts[1])
        except ValueError:
            await call.answer("Некорректный номер предложения", show_alert=True)
            return

        proposal = await db.get_proposal(proposal_id)
        if not proposal:
            await call.answer("Предложение не найдено", show_alert=True)
            return

        warnings = await db.add_warning(proposal["user_id"])
        block_type = "permanent" if warnings >= 3 else "temporary"
        await db.block_user(
            proposal["user_id"],
            blocked_by=call.from_user.id,
            reason=f"Предложение #{proposal_id} не прошло фильтр мата (предупреждение #{warnings})",
            block_type=block_type,
        )

        user_text = (
            "⛔ <b>Вы заблокированы бессрочно</b> за повторные нарушения правил бота."
            if block_type == "permanent"
            else f"⚠️ <b>Вам выдано предупреждение #{warnings}</b> за нарушение правил.\n"
                 "Вы заблокированы на 1 неделю."
        )
        try:
            await bot.send_message(proposal["user_id"], user_text)
        except Exception:
            logger.exception("Не удалось уведомить пользователя о блокировке")

        try:
            await bot.edit_message_text(
                _admin_notification(
                    proposal["id"], proposal["text"], proposal["status"], proposal["admin_response"],
                    extra="🚫 Автор заблокирован главным администратором.",
                ),
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=None,
            )
        except Exception:
            logger.exception("Не удалось обновить сообщение предложения #%s", proposal_id)

        await call.answer("✅ Автор заблокирован")
        return

    await call.answer()


@dp.message_handler(state=ProposalStates.waiting_response)
async def proposal_response(message: types.Message, state: FSMContext):
    data = await state.get_data()
    proposal_id = data.get("proposal_id")
    await state.finish()

    if not proposal_id:
        await message.answer("❌ Ошибка: не определено предложение.")
        return

    db = _get_db(message)
    proposal = await db.get_proposal(proposal_id)
    if not proposal:
        await message.answer("❌ Предложение не найдено.")
        return

    if message.content_type != "text" or not message.text:
        await message.answer("Пожалуйста, отправьте текстовый ответ.")
        return

    response = message.text.strip()
    if response.lower() in ("❌ отмена", "/cancel"):
        await message.answer("❌ Ответ отменён.")
        return

    if len(response) > MAX_RESPONSE_LENGTH:
        await message.answer(f"⚠️ Ответ слишком длинный — максимум {MAX_RESPONSE_LENGTH} символов.")
        return

    await db.set_proposal_response(proposal_id, response)
    updated = await db.get_proposal(proposal_id)

    try:
        await bot.send_message(
            updated["user_id"],
            _user_status_text(updated["id"], updated["status"], updated["admin_response"]),
            reply_markup=get_user_kb(),
        )
        await message.answer("✅ Ответ вместе со статусом отправлен пользователю анонимно.")
    except Exception:
        logger.exception("Не удалось отправить ответ по предложению #%s", proposal_id)
        await message.answer("❌ Не удалось отправить ответ пользователю.")
