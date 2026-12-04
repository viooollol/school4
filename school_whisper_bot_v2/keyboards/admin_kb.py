from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton


def get_admin_main_kb(is_chief: bool = False) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👥 Младшие админы"), KeyboardButton(text="🚫 Заблокированные")],
            [KeyboardButton(text="📅 Отправить расписание")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Админ-панель",
    )
    if is_chief:
        # Одна общая кнопка вместо пяти отдельных — открывает inline-меню с подкатегориями
        kb.keyboard.append([KeyboardButton(text="🎄 Мероприятия и рассылка")])
        kb.keyboard.append([KeyboardButton(text="🔧 Технические работы")])
    return kb


def get_events_inline_kb() -> InlineKeyboardMarkup:
    """Inline-меню под кнопкой 'Мероприятия и рассылка' (только chief)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎁 Добавить мероприятие", callback_data="admin_add_event")],
            [InlineKeyboardButton(text="🗑 Удалить мероприятие", callback_data="admin_delete_event")],
            [InlineKeyboardButton(text="📢 Отправить рассылку", callback_data="admin_broadcast")],
            [InlineKeyboardButton(text="📜 История рассылок", callback_data="admin_broadcast_history")],
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")],
        ]
    )


def get_back_kb() -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🔙 Назад")]],
        resize_keyboard=True,
    )
    return kb
