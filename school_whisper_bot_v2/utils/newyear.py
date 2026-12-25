"""Новогоднее оформление сообщений бота."""

NY_BANNER = "🎄✨ <b>С наступающим Новым годом!</b> ✨🎄"
NY_DIVIDER = "━━━━━━❄️🎄❄️━━━━━━"
NY_FOOTER = "❄️ Пусть новый год принесёт радость, добрые новости и отличные оценки! 🥂"


def ny_header(title: str) -> str:
    """Заголовок с праздничной шапкой и разделителем."""
    return f"{NY_BANNER}\n{NY_DIVIDER}\n{title}"


def ny_footer(extra: str = "") -> str:
    """Праздничная подпись в конце сообщения."""
    return f"{extra}\n\n{NY_FOOTER}" if extra else NY_FOOTER
