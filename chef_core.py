import os
import io
import sqlite3
import secrets
from collections import defaultdict
from PIL import Image
from google import genai
from google.genai import types

GEMINI_CLIENT = genai.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))

FALLBACK_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash"
]

user_fridge_inventory = {}
user_chat_histories = defaultdict(list)
MAX_HISTORY = 16

CHEF_SYSTEM_PROMPT = """你是一位結合「台灣家常快手料理」、「冰箱零浪費清庫存」與「均衡營養學（211餐盤）」的暖心 AI 備餐管家。
【黃金法則】：
1. 台灣在地化：完全符合台灣家庭常見廚具（電鍋、氣炸鍋、平底鍋、快煮鍋）與全聯/傳統市場常見食材調味料（醬油、米酒、蒜頭、薑片、香油、白胡椒）。
2. 極致省時省錢：優先推薦「15 分鐘內零失敗」的清庫存料理，避免要求買一堆冷門香料。
3. 清晰排版結構：
   • 🥗【今日推薦料理名稱】：（附上預估烹飪時間與熱量估算）
   • 🧺【使用食材與比例】：（標註冰箱現有食材 vs. 只需家中常備調味）
   • 👩‍🍳【3 步驟零失敗做法】：（步驟簡潔明快、一看就懂）
   • 💡【管家省錢保鮮小撇步】：（提醒剩餘食材如何保存不變質）
4. 日常在 LINE 聊天問「今天吃什麼 / 外食推薦」時，語氣像貼心室友或家人，控制在 80～150 字內給出高 CP 值建議。一律使用台灣繁體中文。"""

def init_db():
    conn = sqlite3.connect("chef_vip.db")
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS vip_codes (code TEXT PRIMARY KEY, credits INTEGER NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS line_users (user_id TEXT PRIMARY KEY, credits INTEGER NOT NULL DEFAULT 3)")
    c.execute("INSERT OR IGNORE INTO vip_codes (code, credits) VALUES ('CHEF2026VIP', 10)")
    conn.commit()
    conn.close()

init_db()

def get_credits(user_id: str) -> int:
    conn = sqlite3.connect("chef_vip.db")
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO line_users (user_id, credits) VALUES (?, 3)", (user_id,))
    conn.commit()
    val = c.execute("SELECT credits FROM line_users WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.close()
    return val

def use_credit(user_id: str) -> int:
    conn = sqlite3.connect("chef_vip.db")
    c = conn.cursor()
    c.execute("UPDATE line_users SET credits = credits - 1 WHERE user_id = ? AND credits > 0", (user_id,))
    conn.commit()
    rem = c.execute("SELECT credits FROM line_users WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.close()
    return rem

def redeem_code(user_id: str, code_str: str) -> str:
    code = code_str.strip().upper()
    conn = sqlite3.connect("chef_vip.db")
    c = conn.cursor()
    row = c.execute("SELECT credits FROM vip_codes WHERE code = ?", (code,)).fetchone()
    if not row or row[0] <= 0:
        conn.close()
        return "哎呀，這組 VIP 序號無效或已經兌換過囉！請再確認一下有沒有打錯字😊"
    pts = row[0]
    get_credits(user_id)
    c.execute("UPDATE vip_codes SET credits = 0 WHERE code = ?", (code,))
    c.execute("UPDATE line_users SET credits = credits + ? WHERE user_id = ?", (pts, user_id))
    conn.commit()
    total = c.execute("SELECT credits FROM line_users WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.close()
    return f"兌換成功🎉 已幫你儲值【{pts} 次】一週專屬備餐表額度，目前共有【{total} 次】額度！隨時可以請我幫你規劃『一週減脂便當備餐表』喔！"

def create_vip_code(credits: int) -> str:
    new_code = "CK-" + secrets.token_hex(3).upper()
    conn = sqlite3.connect("chef_vip.db")
    conn.execute("INSERT INTO vip_codes (code, credits) VALUES (?, ?)", (new_code, credits))
    conn.commit()
    conn.close()
    return new_code

def call_gemini_text(user_prompt: str, extra_sys: str = "", temp: float = 0.72) -> str:
    sys_p = CHEF_SYSTEM_PROMPT + (f"\n\n【特別任務】：{extra_sys}" if extra_sys else "")
    last_err = ""
    for m in FALLBACK_MODELS:
        try:
            res = GEMINI_CLIENT.models.generate_content(
                model=m,
                contents=user_prompt,
                config=types.GenerateContentConfig(system_instruction=sys_p, temperature=temp)
            )
            if res.text:
                return res.text.strip()
        except Exception as e:
            last_err = str(e)
            continue
    return f"廚房爐火正旺（尖峰忙碌中），請稍等 10 秒再試一次喔！🍳 ({last_err})"

def analyze_fridge_image(user_id: str, image_bytes: bytes) -> str:
    try:
        img = Image.open(io.BytesIO(image_bytes))
        prompt = (
            "請仔細辨識這張照片裡的所有食材、蔬果、肉類或醬料，並完成以下兩件事：\n"
            "1. 📋【冰箱庫存盤點】：條列出你看到的食材名稱。\n"
            "2. 🍳【立刻清庫存快手食譜】：直接用這些食材設計一道『15 分鐘零失敗台灣家常料理』（含材料比例與 3 步驟做法）。"
        )
        for m in FALLBACK_MODELS:
            try:
                res = GEMINI_CLIENT.models.generate_content(
                    model=m,
                    contents=[img, prompt],
                    config=types.GenerateContentConfig(system_instruction=CHEF_SYSTEM_PROMPT, temperature=0.65)
                )
                if res.text:
                    ans = res.text.strip()
                    user_fridge_inventory[user_id] = ans[:300]
                    return ans
            except Exception:
                continue
        return "哎呀，照片光線有點模糊或系統忙碌中，可以再拍一張清楚一點的食材照傳給我嗎？📸"
    except Exception as e:
        return f"讀取照片時發生小狀況，請重新傳送一次照片喔！({e})"

def chat_with_chef(user_id: str, user_text: str) -> str:
    sys_p = CHEF_SYSTEM_PROMPT
    if user_id in user_fridge_inventory:
        sys_p += f"\n\n【使用者剛才拍下的冰箱庫存參考】：\n{user_fridge_inventory[user_id]}"

    hist = user_chat_histories[user_id]
    hist.append({"role": "user", "content": user_text})
    if len(hist) > MAX_HISTORY:
        hist = hist[-MAX_HISTORY:]
        user_chat_histories[user_id] = hist

    contents = [
        types.Content(role=("user" if h["role"] == "user" else "model"), parts=[types.Part.from_text(text=h["content"])])
        for h in hist
    ]

    reply = None
    for m in FALLBACK_MODELS:
        try:
            res = GEMINI_CLIENT.models.generate_content(
                model=m,
                contents=contents,
                config=types.GenerateContentConfig(system_instruction=sys_p, temperature=0.75)
            )
            if res.text:
                reply = res.text.strip()
                break
        except Exception:
            continue

    if not reply:
        reply = "廚房現在有點忙不過來，等我 10 秒鐘再問我一次好嗎？😊"

    user_chat_histories[user_id].append({"role": "assistant", "content": reply})
    return reply
