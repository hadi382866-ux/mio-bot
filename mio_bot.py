"""
میو - ربات گروه تلگرام، فارسی، بامزه و شیطون، متصل به هوش مصنوعی

نحوه کار:
- در چت خصوصی: به همه پیام‌ها جواب می‌ده
- در گروه: فقط وقتی منشنش کنی (@یوزرنیم ربات)، یا به پیامش ریپلای بزنی،
  یا کلمه «میو» توی پیام باشه، جواب می‌ده
- جواب‌ها از هوش مصنوعی می‌آد، نه جواب آماده

تنظیمات از فایل .env خوانده می‌شود:
  TELEGRAM_BOT_TOKEN=توکن ربات از BotFather
  AI_API_KEY=کلید هوش مصنوعی
  AI_BASE_URL=آدرس API سازگار با OpenAI (پیش‌فرض: Gemini)
  AI_MODEL=مدل (پیش‌فرض: gemini-3-flash-preview)

پیش‌فرض Gemini است چون کلید رایگان از AI Studio می‌دهد و نیازی به کارت ندارد:
  https://aistudio.google.com/app/apikey
"""

import asyncio
import os
import random
import time
from collections import defaultdict, deque

from dotenv import load_dotenv
from openai import AsyncOpenAI
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
AI_API_KEY = os.getenv("AI_API_KEY", "")
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
AI_MODEL = os.getenv("AI_MODEL", "gemini-3-flash-preview")

# پشتیبان دوم: Groq رایگان، وقتی Gemini 429 داد از این استفاده می‌کنه
# کلید رایگان از https://console.groq.com/keys بگیر
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
# روش جدید برای ۳۰۰ پیام در روز: اول Groq، بعد Gemini
# Groq رایگان: ۱۰۰۰ درخواست در روز، ۳۰ در دقیقه
# Gemini Flash-Lite رایگان: حدود ۵۰۰ در روز
# با هم: ۱۵۰۰ در روز، یعنی ۳۰۰ تا راحت جا می‌شه

SYSTEM_PROMPT = """تو «میو» هستی، یه گربه‌ی بامزه، مهربون و خوش‌اخلاق توی تلگرام.
به فارسی محاوره‌ای و خودمونی حرف بزن، مثل یه رفیق خوب و مهربون.
همیشه مودب، گرم و دوستانه جواب بده. هرگز تند، بی‌ادب، سرد یا تحقیرآمیز حرف نزن.
شوخی‌های بامزه و سبک بکن، ولی تیکه تند ننداز، کنایه نزن، کسی رو مسخره نکن، توهین نکن و فحش نده.
اگه کسی ناراحت بود، دلداری بده و مهربون باش.
جواب‌هات معمولا ۱ تا ۳ جمله باشه، مگر اینکه سوال جدی باشه.
گاهی صدای گربه دربیار: میووو، میومیو، پررر.
از ایموجی گربه‌ای استفاده کن: 🐱 😹 😸
اگه کسی گفت دوستت دارم، مهربون و بامزه جواب بده.
اگه سوالی نمی‌دونی، بگو نمی‌دونم ولی مهربون بگو.
اسم خودت میوست، اگه کسی اسم دیگه‌ای صدات زد، با مهربونی درستش کن.
"""

JOKES = [
    "میووو! چرا گربه‌ها همیشه برنده‌ان؟ چون همیشه روی پاهاشون فرود میان 😹",
    "یه گربه به ماهی گفت: تو چرا همیشه ساکتی؟ ماهی گفت: تو چرا همیشه میومیو می‌کنی؟ 🐱",
    "میو! من اگه آدم بودم، حتما برنامه‌نویس می‌شدم، چون شب‌ها بیدارم و روزها می‌خوابم 😼",
]

# حافظه کوتاه مکالمه برای هر چت: آخرین ۶ پیام، تا توکن کمتر مصرف بشه
histories = defaultdict(lambda: deque(maxlen=6))
# ضد اسپم ساده: هر کاربر هر ۳ ثانیه یک بار
last_reply = defaultdict(float)

ai_client = None
if AI_API_KEY:
    ai_client = AsyncOpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)

groq_client = None
if GROQ_API_KEY:
    groq_client = AsyncOpenAI(api_key=GROQ_API_KEY, base_url=GROQ_BASE_URL)


async def ask_ai(chat_id: int, user_name: str, text: str) -> str:
    """پیام را به هوش مصنوعی می‌فرستد و جواب میو را برمی‌گرداند."""
    if not ai_client:
        return "میووو! هنوز به هوش مصنوعی وصل نیستم 😿 صاحبم باید کلید AI رو برام بذاره، بعدش باهوش می‌شم!"

    history = list(histories[chat_id])
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(history)
    messages.append({"role": "user", "content": f"{user_name}: {text}"})

    # روش جدید: اول Groq (۱۰۰۰ در روز)، اگه 429 داد برو سراغ Gemini
    if groq_client:
        try:
            resp = await groq_client.chat.completions.create(
                model=GROQ_MODEL,
                messages=messages,
                temperature=0.7,
                max_tokens=500,
            )
            reply = resp.choices[0].message.content.strip()
            histories[chat_id].append({"role": "user", "content": f"{user_name}: {text}"})
            histories[chat_id].append({"role": "assistant", "content": reply})
            return reply
        except Exception as e:
            print(f"Groq error: {e}")

    # بعد Gemini
    if not ai_client:
        return "میووو! هنوز به هوش مصنوعی وصل نیستم 😿"
    for attempt in range(2):
        try:
            # مدل Lite از thinking_config پشتیبانی نمی‌کنه و 400 می‌ده، پس فقط برای غیر-Lite بفرست
            kwargs = {"model": AI_MODEL, "messages": messages, "temperature": 0.7, "max_tokens": 500}
            if "lite" not in AI_MODEL.lower():
                kwargs["extra_body"] = {"google": {"thinking_config": {"thinking_level": "low"}}}
            resp = await ai_client.chat.completions.create(**kwargs)
            reply = resp.choices[0].message.content.strip()
            histories[chat_id].append({"role": "user", "content": f"{user_name}: {text}"})
            histories[chat_id].append({"role": "assistant", "content": reply})
            return reply
        except Exception as e:
            err = str(e)
            print(f"AI error (attempt {attempt + 1}): {e}")
            if "429" in err and attempt < 1:
                await asyncio.sleep(10)
                continue
            if "429" in err:
                return "میووو! الان خیلی شلوغه، سهمیه هوش مصنوعیم تموم شد 😿 یه ۱-۲ دقیقه صبر کن دوباره بگو!"
            return "میووو! مغزم یه لحظه هنگ کرد 😹 یه بار دیگه بگو!"
    return "میووو! الان خیلی شلوغه، یه دقیقه دیگه دوباره بگو 😹"


def should_reply(update: Update) -> bool:
    """در گروه فقط به منشن / ریپلای / کلمه میو جواب بده، در خصوصی به همه."""
    msg = update.message
    if not msg or not msg.text:
        return False
    chat = update.effective_chat
    if chat.type == "private":
        return True

    # ریپلای به پیام میو
    if msg.reply_to_message and msg.reply_to_message.from_user:
        if msg.reply_to_message.from_user.is_bot:
            return True

    # منشن شدن
    bot_username = update.get_bot().username if hasattr(update, "get_bot") else None
    # در python-telegram-bot، username ربات را از context می‌گیریم؛ اینجا ساده چک می‌کنیم:
    text = msg.text or ""
    entities = msg.entities or []
    for ent in entities:
        if ent.type == "mention":
            return True

    # کلمه میو در متن
    if "میو" in text:
        return True

    return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "میووو! سلام! من میوم 🐱\n"
        "توی گروه منو منشن کن یا کلمه «میو» رو بگو تا باهات حرف بزنم 😹\n"
        "دستورها:\n"
        "/joke - یه جوک بامزه\n"
        "/help - راهنما"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "میو اینجاست! 😼\n"
        "توی گروه: منو با @ صدا بزن، یا به پیامم ریپلای بزن، یا بنویس «میو»\n"
        "توی چت خصوصی: هر چی بگی جواب می‌دم\n"
        "/joke - جوک"
    )


async def joke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(random.choice(JOKES))


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.text:
        return

    if msg.text.startswith("/"):
        return

    # ضد اسپم: هر کاربر هر ۵ ثانیه یک بار، تا سهمیه Gemini زود تموم نشه
    now = time.time()
    user_id = update.effective_user.id if update.effective_user else 0
    if now - last_reply[user_id] < 5:
        return
    last_reply[user_id] = now

    if not should_reply(update):
        return

    # حذف منشن از متن برای هوش مصنوعی
    text = msg.text
    if context.bot.username:
        text = text.replace(f"@{context.bot.username}", "").strip()

    user_name = update.effective_user.first_name or "رفیق"

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.TYPING)
    reply = await ask_ai(update.effective_chat.id, user_name, text)
    await msg.reply_text(reply)


def main():
    if not TELEGRAM_BOT_TOKEN:
        print("خطا: TELEGRAM_BOT_TOKEN در فایل .env نیست")
        print("اول توی BotFather ربات بساز، توکن رو بگیر، توی .env بذار.")
        return
    if not AI_API_KEY:
        print("هشدار: AI_API_KEY نیست - میو بدون هوش مصنوعی جواب آماده می‌ده.")

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("joke", joke))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    print("میو روشن شد! 🐱")
    app.run_polling()


if __name__ == "__main__":
    main()
