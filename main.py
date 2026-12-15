import asyncio
import logging
from datetime import datetime

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import BigInteger, String, Integer, Float, DateTime, select

from dotenv import load_dotenv
import os

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))

class Base(DeclarativeBase):
    pass

class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recipient: Mapped[str] = mapped_column(String(64))
    stars: Mapped[int] = mapped_column(Integer)
    amount: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

engine = create_async_engine("sqlite+aiosqlite:///bot.db")
async_session = async_sessionmaker(engine, expire_on_commit=False)

async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

class OrderState(StatesGroup):
    waiting_recipient = State()

def packages_kb():
    packages = [50, 100, 250, 500, 1000, 2500]
    buttons = []
    for p in packages:
        price = round(p * 1.2, 2)
        buttons.append([InlineKeyboardButton(
            text=f"⭐ {p} звёзд — {price} ₽",
            callback_data=f"pack_{p}"
        )])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def paid_kb(order_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Я оплатил", callback_data=f"paid_{order_id}")]
    ])

def admin_kb(order_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Выдано", callback_data=f"done_{order_id}"),
            InlineKeyboardButton(text="❌ Отменить", callback_data=f"cancel_{order_id}")
        ]
    ])

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "👋 Добро пожаловать в <b>Звёздный Магазин</b>!\n\n"
        "Здесь ты можешь купить Telegram Stars по выгодной цене.\n\n"
        "Выбери пакет:",
        reply_markup=packages_kb(),
        parse_mode="HTML"
    )

@dp.callback_query(F.data.startswith("pack_"))
async def choose_package(callback: CallbackQuery, state: FSMContext):
    stars = int(callback.data.split("_")[1])
    amount = round(stars * 1.2, 2)

    await state.update_data(stars=stars, amount=amount)
    await state.set_state(OrderState.waiting_recipient)

    await callback.message.edit_text(
        f"Ты выбрал: <b>{stars} звёзд</b> за <b>{amount} ₽</b>\n\n"
        "Теперь отправь <b>username</b> человека, которому нужно начислить звёзды.\n"
        "(например: @username)",
        parse_mode="HTML"
    )
    await callback.answer()

@dp.message(OrderState.waiting_recipient)
async def get_recipient(message: Message, state: FSMContext):
    recipient = message.text.strip().lstrip("@")
    if not recipient:
        await message.answer("Пожалуйста, отправь корректный username.")
        return

    data = await state.get_data()
    stars = data["stars"]
    amount = data["amount"]

    async with async_session() as session:
        order = Order(
            user_id=message.from_user.id,
            username=message.from_user.username,
            recipient=recipient,
            stars=stars,
            amount=amount,
            status="pending"
        )
        session.add(order)
        await session.commit()
        await session.refresh(order)
        order_id = order.id

    await state.clear()

    text = (
        f"📦 <b>Заказ #{order_id}</b>\n\n"
        f"⭐ Звёзд: <b>{stars}</b>\n"
        f"👤 Получатель: <b>@{recipient}</b>\n"
        f"💰 К оплате: <b>{amount} ₽</b>\n\n"
        f"<b>Реквизиты для оплаты:</b>\n"
        f"🏦 Банк: <b>Альфа-Банк</b>\n"
        f"💳 Карта: <code>2200 1545 8305 4738</code>\n\n"
        f"После оплаты нажми кнопку ниже 👇"
    )

    await message.answer(text, reply_markup=paid_kb(order_id), parse_mode="HTML")

@dp.callback_query(F.data.startswith("paid_"))
async def user_paid(callback: CallbackQuery):
    order_id = int(callback.data.split("_")[1])

    async with async_session() as session:
        result = await session.execute(select(Order).where(Order.id == order_id))
        order = result.scalar_one_or_none()

        if not order or order.status != "pending":
            await callback.answer("Заказ не найден или уже обработан", show_alert=True)
            return

        order.status = "paid"
        await session.commit()

    await callback.message.edit_text(
        callback.message.text + "\n\n⏳ <b>Ожидаем подтверждения оплаты...</b>",
        parse_mode="HTML"
    )

    admin_text = (
        f"🆕 <b>Новый заказ #{order.id}</b>\n\n"
        f"От: @{order.username or 'без username'} (ID: <code>{order.user_id}</code>)\n"
        f"⭐ Звёзд: <b>{order.stars}</b>\n"
        f"👤 Получатель: <b>@{order.recipient}</b>\n"
        f"💰 Сумма: <b>{order.amount} ₽</b>\n"
        f"📅 {order.created_at.strftime('%d.%m.%Y %H:%M')}"
    )

    await bot.send_message(ADMIN_ID, admin_text, reply_markup=admin_kb(order.id), parse_mode="HTML")
    await callback.answer("Заявка отправлена администратору")

@dp.callback_query(F.data.startswith("done_"))
async def order_done(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = int(callback.data.split("_")[1])

    async with async_session() as session:
        result = await session.execute(select(Order).where(Order.id == order_id))
        order = result.scalar_one_or_none()

        if not order:
            await callback.answer("Заказ не найден", show_alert=True)
            return

        order.status = "completed"
        await session.commit()

    await callback.message.edit_text(
        callback.message.text + "\n\n✅ <b>Статус: Выдано</b>",
        parse_mode="HTML"
    )

    try:
        await bot.send_message(
            order.user_id,
            f"✅ Ваш заказ #{order.id} выполнен!\n"
            f"⭐ {order.stars} звёзд отправлены на @{order.recipient}"
        )
    except:
        pass

    await callback.answer("Заказ отмечен как выполненный")

@dp.callback_query(F.data.startswith("cancel_"))
async def order_cancel(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = int(callback.data.split("_")[1])

    async with async_session() as session:
        result = await session.execute(select(Order).where(Order.id == order_id))
        order = result.scalar_one_or_none()

        if not order:
            await callback.answer("Заказ не найден", show_alert=True)
            return

        order.status = "cancelled"
        await session.commit()

    await callback.message.edit_text(
        callback.message.text + "\n\n❌ <b>Статус: Отменён</b>",
        parse_mode="HTML"
    )

    try:
        await bot.send_message(
            order.user_id,
            f"❌ Заказ #{order.id} был отменён.\n"
            f"Если вы уже оплатили — свяжитесь с поддержкой."
        )
    except:
        pass

    await callback.answer("Заказ отменён")

@dp.message(Command("orders"))
async def my_orders(message: Message):
    async with async_session() as session:
        result = await session.execute(
            select(Order).where(Order.user_id == message.from_user.id).order_by(Order.id.desc()).limit(10)
        )
        orders = result.scalars().all()

    if not orders:
        await message.answer("У вас пока нет заказов.")
        return

    text = "📋 <b>Ваши последние заказы:</b>\n\n"
    status_emoji = {
        "pending": "⏳",
        "paid": "💳",
        "completed": "✅",
        "cancelled": "❌"
    }

    for o in orders:
        text += f"{status_emoji.get(o.status, '❓')} #{o.id} — {o.stars}⭐ — {o.amount}₽ — @{o.recipient}\n"

    await message.answer(text, parse_mode="HTML")

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    async with async_session() as session:
        result = await session.execute(
            select(Order).where(Order.status == "paid").order_by(Order.id.desc()).limit(15)
        )
        orders = result.scalars().all()

    if not orders:
        await message.answer("Нет заказов, ожидающих выдачи.")
        return

    for order in orders:
        text = (
            f"🆕 <b>Заказ #{order.id}</b>\n"
            f"От: @{order.username or '—'} (<code>{order.user_id}</code>)\n"
            f"⭐ {order.stars} | 👤 @{order.recipient}\n"
            f"💰 {order.amount} ₽"
        )
        await message.answer(text, reply_markup=admin_kb(order.id), parse_mode="HTML")

async def main():
    await init_db()
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
