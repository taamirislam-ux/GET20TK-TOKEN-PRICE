import asyncio
import hashlib
import math
import os
import time

from aiohttp import ClientSession, ClientTimeout, web

TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = os.environ["RENDER_EXTERNAL_URL"]  # Render নিজেই দেয়
SECRET = hashlib.sha256(TOKEN.encode()).hexdigest()
CG_KEY = os.environ["CG_API_KEY"]
PRICE_API = "https://api.coingecko.com/api/v3/simple/price"
CACHE = {}  # coin -> (সময়, দাম); ফ্রি লিমিট বাঁচায় ও দ্রুত করে

HELP = "লিখুন:\nbtc  (দাম)\nbtc 0.5  (মোট দাম)\n125.5 40  (নিজের দাম × পরিমাণ)"


def num(text):
    try:
        value = float(text.replace(",", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def layout(coin, qty, price):
    name = coin.lower()
    return f"{qty:,.8g} {name} ={price * qty:,.8g}$\n✅✅✅✅✅\n1 {name}= {price:,.8g}$"


async def answer(session, text):
    parts = text.lower().split()
    if len(parts) not in (1, 2):
        return HELP

    nums = [num(p) for p in parts]
    if len(parts) == 2 and None not in nums:
        return f"{nums[0]:,.8g} × {nums[1]:,.8g} = {nums[0] * nums[1]:,.2f}"

    words = [p for p, n in zip(parts, nums) if n is None]
    if len(words) != 1 or not (words[0].isascii() and words[0].isalnum()):
        return HELP
    coin = words[0].upper()
    qty = next((n for n in nums if n is not None), 1.0)

    if coin == "USDT":
        return layout(coin, qty, 1.0)
    saved = CACHE.get(coin)
    if saved and time.monotonic() - saved[0] < 60:
        price = saved[1]
    else:
        try:
            async with session.get(
                PRICE_API,
                params={"symbols": coin.lower(), "vs_currencies": "usd"},
                headers={"x-cg-demo-api-key": CG_KEY},
            ) as r:
                r.raise_for_status()
                data = await r.json()
            if coin.lower() not in data:
                return f"{coin} পাওয়া যায়নি।\n\n{HELP}"
            price = float(data[coin.lower()]["usd"])
        except Exception:
            return "এখন দাম আনা যাচ্ছে না, একটু পরে চেষ্টা করুন।"
        CACHE[coin] = (time.monotonic(), price)

    return layout(coin, qty, price)


SEEN_ALBUMS = set()
TASKS = set()


async def announce(session, msg):
    album = msg.get("media_group_id")
    if album:  # একসাথে অনেক ছবি হলে একবারই বলবে
        if album in SEEN_ALBUMS:
            return
        SEEN_ALBUMS.add(album)
    task = asyncio.create_task(mention_all(session, msg["chat"]["id"]))
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)


async def mention_all(session, chat_id):
    names = os.environ.get("MENTIONS", "").replace(",", " ").split()
    for i in range(0, len(names), 5):  # প্রতি মেসেজে ৫ জন
        try:
            async with session.post(
                f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": "📢 নতুন পোস্ট!\n" + " ".join(names[i:i + 5]),
                },
            ) as r:
                print("mention:", r.status)
        except Exception as e:
            print("mention failed:", type(e).__name__)
        await asyncio.sleep(3)  # টেলিগ্রামের লিমিটের জন্য বিরতি


async def webhook(request):
    if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
        return web.Response(status=403)
    msg = (await request.json()).get("message") or {}
    if msg.get("is_automatic_forward"):  # লিংক করা চ্যানেলের পোস্ট
        await announce(request.app["session"], msg)
        return web.Response()
    text = msg.get("text")
    if not text:
        return web.Response()
    in_group = msg["chat"].get("type") in ("group", "supergroup")
    if in_group:
        # গ্রুপে শুধু "0.5 bnb" ধরনের মেসেজে উত্তর, বাকি সব চুপ
        parts = text.split()
        if len(parts) != 2 or all(num(p) is None for p in parts):
            return web.Response()
    reply = HELP if text.startswith("/") else await answer(request.app["session"], text)
    if in_group and HELP in reply:
        return web.Response()
    # webhook এর response-এই উত্তর পাঠানো, তাই আলাদা request লাগে না
    return web.json_response(
        {"method": "sendMessage", "chat_id": msg["chat"]["id"], "text": reply}
    )


async def health(request):
    return web.Response(text="OK")


async def lifecycle(app):
    app["session"] = ClientSession(timeout=ClientTimeout(total=5))
    async with app["session"].post(
        f"https://api.telegram.org/bot{TOKEN}/setWebhook",
        json={"url": f"{BASE_URL}/webhook", "secret_token": SECRET},
    ) as r:
        print("setWebhook:", await r.text())
    yield
    await app["session"].close()


app = web.Application()
app.add_routes([web.get("/", health), web.post("/webhook", webhook)])
app.cleanup_ctx.append(lifecycle)

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
