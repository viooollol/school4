"""Автотесты функции «Предложение президенту».

Запуск: python -m unittest discover -s tests -v
"""

import asyncio
import os
import tempfile
import unittest
import time
from unittest.mock import patch

from aiogram import Bot, types

from config import CHIEF_ADMIN_IDS, contains_profanity
from database.db import Database
from loader import bot, dp
from handlers import proposal_handlers as ph
import main  # noqa: F401 — регистрация хендлеров


USER_ID = 111222333
CHIEF_ID = CHIEF_ADMIN_IDS[0]
JUNIOR_ID = 999888777


def make_message(user_id: int, text: str, first_name: str = "Тестовый", username: str = "secret_user"):
    return types.Message(
        message_id=100,
        date=int(time.time()),
        chat={"id": user_id, "type": "private"},
        **{"from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username}},
        text=text,
    )


def make_call(user_id: int, data: str, chat_id: int | None = None):
    chat_id = chat_id or user_id
    return types.CallbackQuery(
        id="cb1",
        **{"from": {
            "id": user_id,
            "is_bot": False,
            "first_name": "Chief" if user_id in CHIEF_ADMIN_IDS else "Junior",
            "username": "chief_or_junior",
        }},
        chat_instance="ci",
        message={
            "message_id": 200,
            "date": int(time.time()),
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": CHIEF_ID, "is_bot": False, "first_name": "Chief"},
            "text": "📜 Предложение президенту #1",
        },
        data=data,
    )


async def dispatch(update: types.Update):
    """Эмулируем production: каждое updating обрабатывается в отдельной asyncio-задаче."""
    return await asyncio.create_task(dp.process_update(update))


class ProposalFeatureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = Database(self.tmp.name)
        await self.db.init()
        await self.db.accept_rules(USER_ID)
        await self.db.accept_rules(CHIEF_ID)
        bot.db = self.db
        Bot.set_current(bot)

        self.sent = []
        self.edited = []
        self.alerts = []

        async def fake_send_message(chat_id, text, *args, **kwargs):
            self.sent.append((chat_id, text, kwargs.get("reply_markup")))
            return types.Message(
                message_id=len(self.sent) + 500,
                date=int(time.time()),
                chat={"id": chat_id, "type": "private"},
                **{"from": {"id": 1, "is_bot": True, "first_name": "Bot"}},
                text=text,
            )

        async def fake_edit_message_text(text, chat_id=None, message_id=None, *args, **kwargs):
            self.edited.append((chat_id, message_id, text, kwargs.get("reply_markup")))

        async def fake_answer_callback_query(callback_query_id, *args, **kwargs):
            self.alerts.append((callback_query_id, kwargs))

        self.patches = [
            patch.object(bot, "send_message", side_effect=fake_send_message),
            patch.object(bot, "edit_message_text", side_effect=fake_edit_message_text),
            patch.object(bot, "answer_callback_query", side_effect=fake_answer_callback_query),
        ]
        for p in self.patches:
            p.start()

    async def asyncTearDown(self):
        for p in self.patches:
            p.stop()
        os.remove(self.tmp.name)
        # чистим FSM-состояния между тестами
        for uid in (USER_ID, CHIEF_ID, JUNIOR_ID):
            st = dp.current_state(chat=uid, user=uid)
            await st.finish()

    def sent_to(self, chat_id: int):
        return [item for item in self.sent if item[0] == chat_id]

    async def test_1_routing_button_and_submit(self):
        """Кнопка перехватывается до анонимного хендлера, предложение уходит только chief."""
        msg = make_message(USER_ID, ph.PROPOSAL_BUTTON)
        await dispatch(types.Update(update_id=1, message=msg))
        st = dp.current_state(chat=USER_ID, user=USER_ID)
        self.assertEqual(await st.get_state(), ph.ProposalStates.waiting_text.state)
        self.assertTrue(any("анонимно" in t for _, t, _ in self.sent_to(USER_ID)))

        self.sent.clear()
        text = "Прошу обратить внимание на проблему в столовой"
        await dispatch(types.Update(update_id=2, message=make_message(USER_ID, text)))

        proposals = await self.db.get_user_proposals(USER_ID)
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["text"], text)
        self.assertEqual(proposals[0]["status"], "pending")
        self.assertIsNone(await st.get_state())

        chief_msgs = self.sent_to(CHIEF_ID)
        self.assertEqual(len(chief_msgs), 1)
        self.assertIn(text, chief_msgs[0][1])
        self.assertIn("Одобрить", str(chief_msgs[0][2]))
        self.assertIn("Отклонить", str(chief_msgs[0][2]))
        self.assertIn("На модерации", str(chief_msgs[0][2]))
        # анонимность: ника и имени пользователя нет в уведомлении
        self.assertNotIn("secret_user", chief_msgs[0][1])
        self.assertNotIn("Тестовый", chief_msgs[0][1])
        self.assertNotIn(str(USER_ID), chief_msgs[0][1])
        # младшему админу предложение не приходит
        self.assertEqual(self.sent_to(JUNIOR_ID), [])
        # пользователь видит подтверждение и статус
        user_msg = self.sent_to(USER_ID)[0][1]
        self.assertIn("Ожидает решения", user_msg)

    async def test_2_profanity_filter_matches_anon_filter(self):
        """Тот же фильтр матов: предложение не допускается, chief получает уведомление о нарушении."""
        bad_word = contains_profanity("это блять тест")
        self.assertIsNotNone(bad_word)
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), dp.current_state(chat=USER_ID, user=USER_ID))
        self.sent.clear()
        await dispatch(types.Update(update_id=3, message=make_message(USER_ID, "это блять тест")))

        proposals = await self.db.get_user_proposals(USER_ID)
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["status"], "filtered")
        self.assertEqual(proposals[0]["filtered_word"], bad_word)
        self.assertIsNone(await self.db.get_active_proposal(USER_ID))
        user_msg = self.sent_to(USER_ID)[0][1]
        self.assertIn("запрещённое слово", user_msg)
        self.assertIn("Отклонено фильтром", user_msg)
        chief_msg = self.sent_to(CHIEF_ID)[0]
        self.assertIn("не прошло фильтр мата", chief_msg[1])
        self.assertIn("Заблокировать автора", str(chief_msg[2]))
        self.assertNotIn("Одобрить", str(chief_msg[2]))

        # Отфильтрованное предложение нельзя одобрить или ответить
        pid = proposals[0]["id"]
        call = make_call(CHIEF_ID, f"proposal_decision:{pid}:approved")
        await ph.proposal_callback(call, dp.current_state(chat=CHIEF_ID, user=CHIEF_ID))
        self.assertEqual((await self.db.get_proposal(pid))["status"], "filtered")
        self.assertIn("фильтром", str(self.alerts[-1][1]))

    async def test_3_html_escaping(self):
        """Пользовательский HTML не ломает отправку и экранируется."""
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), dp.current_state(chat=USER_ID, user=USER_ID))
        self.sent.clear()
        await dispatch(types.Update(update_id=4, message=make_message(USER_ID, "Жалоба <b>тест</b> & проверка")))
        chief_text = self.sent_to(CHIEF_ID)[0][1]
        self.assertIn("&lt;b&gt;тест&lt;/b&gt; &amp; проверка", chief_text)
        self.assertNotIn("<b>тест</b>", chief_text)

    async def test_4_decisions_and_status_notifications(self):
        """Одобрить / Отклонить / На модерации меняют статус и уведомляют пользователя."""
        pid = await self.db.add_proposal(USER_ID, "Предложение по расписанию")
        st_chief = dp.current_state(chat=CHIEF_ID, user=CHIEF_ID)

        for status, label in (
            ("moderation", "На модерации"),
            ("approved", "Одобрено"),
            ("rejected", "Отклонено"),
        ):
            self.sent.clear()
            self.edited.clear()
            await ph.proposal_callback(
                make_call(CHIEF_ID, f"proposal_decision:{pid}:{status}"), st_chief
            )
            self.assertEqual((await self.db.get_proposal(pid))["status"], status)
            user_msgs = self.sent_to(USER_ID)
            self.assertEqual(len(user_msgs), 1)
            self.assertIn(label, user_msgs[0][1])
            self.assertEqual(len(self.edited), 1)
            self.assertIn(label, self.edited[0][2])

    async def test_5_chief_only(self):
        """Младший админ и обычный пользователь не могут менять статус."""
        pid = await self.db.add_proposal(USER_ID, "Тест прав доступа")
        for uid in (JUNIOR_ID, USER_ID):
            await ph.proposal_callback(
                make_call(uid, f"proposal_decision:{pid}:approved"),
                dp.current_state(chat=uid, user=uid),
            )
            self.assertEqual((await self.db.get_proposal(pid))["status"], "pending")
            self.assertIn("Только для главного", str(self.alerts[-1][1]))

    async def test_6_response_visible_to_user(self):
        """Ответ chief сохраняется и отображается вместе со статусом и в «Моих предложениях»."""
        pid = await self.db.add_proposal(USER_ID, "Жалоба на шум")
        await self.db.update_proposal_status(pid, "approved", decided_by=CHIEF_ID)
        st_chief = dp.current_state(chat=CHIEF_ID, user=CHIEF_ID)

        await ph.proposal_callback(make_call(CHIEF_ID, f"proposal_reply:{pid}"), st_chief)
        self.assertEqual(await st_chief.get_state(), ph.ProposalStates.waiting_response.state)

        self.sent.clear()
        await dispatch(types.Update(update_id=5, message=make_message(CHIEF_ID, "Мы разберёмся, спасибо!")))
        self.assertIsNone(await st_chief.get_state())
        self.assertEqual((await self.db.get_proposal(pid))["admin_response"], "Мы разберёмся, спасибо!")
        user_msg = self.sent_to(USER_ID)[0][1]
        self.assertIn("Одобрено", user_msg)
        self.assertIn("Мы разберёмся, спасибо!", user_msg)

        self.sent.clear()
        await dispatch(types.Update(update_id=6, message=make_message(USER_ID, ph.MY_PROPOSALS_BUTTON)))
        my_text = self.sent_to(USER_ID)[0][1]
        self.assertIn(f"#{pid}", my_text)
        self.assertIn("Одобрено", my_text)
        self.assertIn("Мы разберёмся, спасибо!", my_text)

    async def test_7_single_active_proposal(self):
        """Нельзя создать второе предложение, пока первое на рассмотрении."""
        await self.db.add_proposal(USER_ID, "Первое предложение")
        self.sent.clear()
        await dispatch(types.Update(update_id=7, message=make_message(USER_ID, ph.PROPOSAL_BUTTON)))
        self.assertEqual(len(await self.db.get_user_proposals(USER_ID)), 1)
        self.assertIn("уже есть предложение", self.sent_to(USER_ID)[0][1])
        self.assertIn("Ожидает решения", self.sent_to(USER_ID)[0][1])

    async def test_8_gating_rules_block_maintenance(self):
        """Правила, блокировка и тех. работы работают так же, как для анонимных сообщений."""
        st = dp.current_state(chat=USER_ID, user=USER_ID)
        await self.db.set_maintenance_mode(True)
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), st)
        self.assertIn("технических работах", self.sent_to(USER_ID)[-1][1])
        self.assertIsNone(await st.get_state())
        await self.db.set_maintenance_mode(False)

        await self.db.block_user(USER_ID, blocked_by=CHIEF_ID, block_type="temporary")
        self.sent.clear()
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), st)
        self.assertEqual(self.sent_to(USER_ID), [])

        await self.db.unblock_user(USER_ID, unblocked_by=CHIEF_ID)
        async with self.db._connect() as conn:
            await conn.execute("DELETE FROM user_rules_accepted WHERE user_id = ?", (USER_ID,))
            await conn.commit()
        self.sent.clear()
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), st)
        self.assertIn("правила", self.sent_to(USER_ID)[-1][1])
        self.assertIsNone(await st.get_state())

    async def test_9_block_author_of_filtered_proposal(self):
        """Chief может заблокировать автора отфильтрованного предложения (та же система предупреждений)."""
        pid = await self.db.add_proposal(USER_ID, "блять", status="filtered", filtered_word="блять")
        await ph.proposal_callback(
            make_call(CHIEF_ID, f"proposal_block:{pid}"),
            dp.current_state(chat=CHIEF_ID, user=CHIEF_ID),
        )
        self.assertTrue(await self.db.is_blocked(USER_ID))
        self.assertIn("предупреждение #1", self.sent_to(USER_ID)[-1][1])
        self.assertIn("Автор заблокирован", self.edited[-1][2])

    async def test_12_user_keyboard_layout(self):
        """«Школьные мероприятия» на первом месте и каждая кнопка на отдельной строке."""
        rows = ph.get_user_kb().keyboard
        self.assertEqual(rows[0], [types.KeyboardButton(text=ph.EVENTS_BUTTON)])
        self.assertEqual(rows[1], [types.KeyboardButton(text=ph.PROPOSAL_BUTTON)])
        self.assertEqual(rows[2], [types.KeyboardButton(text=ph.MY_PROPOSALS_BUTTON)])
        self.assertTrue(ph.get_user_kb().resize_keyboard)

    async def test_11_callback_routing_end_to_end(self):
        """Проверяем реальную маршрутизацию CallbackQuery через dispatcher."""
        pid = await self.db.add_proposal(USER_ID, "Предложение через dispatcher")
        update = types.Update(
            update_id=11,
            callback_query=make_call(CHIEF_ID, f"proposal_decision:{pid}:approved"),
        )
        await dispatch(update)
        self.assertEqual((await self.db.get_proposal(pid))["status"], "approved")
        self.assertIn("Одобрено", self.sent_to(USER_ID)[-1][1])
        self.assertEqual(self.alerts[-1][1]["text"], "✅ Статус: ✅ Одобрено")

        # Повторное нажатие той же кнопки не шлёт дубликат пользователю
        count_before = len(self.sent_to(USER_ID))
        await dispatch(types.Update(
            update_id=12,
            callback_query=make_call(CHIEF_ID, f"proposal_decision:{pid}:approved"),
        ))
        self.assertEqual(len(self.sent_to(USER_ID)), count_before)
        self.assertIn("уже", self.alerts[-1][1]["text"])

    async def test_10_cancel_flow(self):
        """Отмена по кнопке и текстом не оставляет зависшего состояния."""
        st = dp.current_state(chat=USER_ID, user=USER_ID)
        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), st)
        await ph.proposal_callback(make_call(USER_ID, "proposal_cancel", chat_id=USER_ID), st)
        self.assertIsNone(await st.get_state())
        self.assertIn("отменена", self.edited[-1][2])

        await ph.proposal_button(make_message(USER_ID, ph.PROPOSAL_BUTTON), st)
        await dispatch(types.Update(update_id=8, message=make_message(USER_ID, "❌ Отмена")))
        self.assertIsNone(await st.get_state())


if __name__ == "__main__":
    unittest.main()
