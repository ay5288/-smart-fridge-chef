import os
import uuid
import asyncio
import concurrent.futures
import edge_tts
from mutagen.mp3 import MP3
from linebot.v3 import WebhookHandler
from linebot.v3.messaging import (
    Configuration, ApiClient, MessagingApi, MessagingApiBlob,
    ReplyMessageRequest, TextMessage, AudioMessage,
    ShowLoadingAnimationRequest, QuickReply, QuickReplyItem, MessageAction, CameraAction, CameraRollAction
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent, ImageMessageContent
import chef_core as core

LINE_CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "")
LINE_CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "")
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "")

configuration = Configuration(access_token=LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)

def make_voice_bubble(text: str):
    if not PUBLIC_URL:
        return None
    try:
        clean = "".join(c for c in text if c.isalnum() or c in "，。！？、：；「」() \n")
        if not clean.strip():
            return None
        fname = f"voice_{uuid.uuid4().hex[:8]}.mp3"
        async def _gen():
            comm = edge_tts.Communicate(clean, "zh-TW-HsiaoChenNeural", rate="+5%")
            await comm.save(fname)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            ex.submit(asyncio.run, _gen()).result()
        dur_ms = int(MP3(fname).info.length * 1000)
        return AudioMessage(original_content_url=f"{PUBLIC_URL}/static/{fname}", duration=dur_ms)
    except Exception as e:
        print("語音略過:", e)
        return None

def build_chef_quick_reply():
    items = [
        QuickReplyItem(action=CameraAction(label="📸 拍冰箱變食譜")),
        QuickReplyItem(action=CameraRollAction(label="🖼️ 選食材照片")),
        QuickReplyItem(action=MessageAction(label="🎲 今晚外食吃什麼", text="我今天懶得煮，幫我推薦預算150元內的健康外食選擇！")),
        QuickReplyItem(action=MessageAction(label="👑 一週備餐計畫(VIP)", text="請幫我規劃一週五天減脂省錢帶便當備餐表")),
        QuickReplyItem(action=MessageAction(label="🛒 生成全聯採買清單", text="請幫我整理一份本週健康備餐的全聯採買清單")),
        QuickReplyItem(action=MessageAction(label="🎫 查詢備餐額度", text="查詢額度"))
    ]
    return QuickReply(items=items)

def split_into_bubbles(text: str) -> list:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if len(paragraphs) <= 1 or len(text) < 180:
        return [TextMessage(text=text)]
    mid = len(paragraphs) // 2
    return [TextMessage(text="\n\n".join(paragraphs[:mid])), TextMessage(text="\n\n".join(paragraphs[mid:]))]

@handler.add(MessageEvent, message=ImageMessageContent)
def handle_image_msg(event):
    uid = event.source.user_id
    with ApiClient(configuration) as api_client:
        line_api = MessagingApi(api_client)
        blob_api = MessagingApiBlob(api_client)
        try:
            line_api.show_loading_animation(ShowLoadingAnimationRequest(chatId=uid, loadingSeconds=15))
        except Exception:
            pass

        img_bytes = blob_api.get_message_content(event.message.id)
        ans = core.analyze_fridge_image(uid, img_bytes)
        msgs = split_into_bubbles(ans)
        v_msg = make_voice_bubble(ans)
        if v_msg:
            msgs.append(v_msg)
        msgs[-1].quick_reply = build_chef_quick_reply()
        line_api.reply_message_with_http_info(ReplyMessageRequest(reply_token=event.reply_token, messages=msgs))

@handler.add(MessageEvent, message=TextMessageContent)
def handle_text_msg(event):
    uid = event.source.user_id
    txt = event.message.text.strip()

    with ApiClient(configuration) as api_client:
        line_api = MessagingApi(api_client)
        try:
            line_api.show_loading_animation(ShowLoadingAnimationRequest(chatId=uid, loadingSeconds=10))
        except Exception:
            pass

        if txt in ["清除記憶", "重新開始"]:
            core.user_chat_histories[uid].clear()
            msgs = [TextMessage(text="廚房檯面已經幫你清空囉！今天冰箱裡還剩哪些食材呢？直接拍照或打字告訴我吧🍳")]
        elif txt in ["查詢額度", "點數"]:
            msgs = [TextMessage(text=f"你目前還有【{core.get_credits(uid)} 次】VIP 一週客製備餐表額度喔！🥗")]
        elif txt.startswith("兌換"):
            msgs = [TextMessage(text=core.redeem_code(uid, txt.replace("兌換", "").strip()))]
        elif any(kw in txt for kw in ["一週備餐", "便當計畫", "減脂菜單", "帶便當"]):
            if core.get_credits(uid) <= 0:
                msgs = [TextMessage(text="你的免費一週備餐表額度用完囉～想解鎖完整【一週五天減脂省錢帶便當備餐表＋採買清單】，請輸入「兌換 您的VIP序號」（測試碼：兌換 CHEF2026VIP）！🥗")]
            else:
                ans = core.call_gemini_text(
                    f"使用者需求：{txt}",
                    "請為台灣上班族規劃一份【週一至週五・省時減脂帶便當備餐計畫】（含週末 1 小時備料步驟與全聯採買總表，約 320 字）。"
                )
                rem = core.use_credit(uid)
                msgs = split_into_bubbles(ans + f"\n\n（🎫 本次使用 1 次 VIP 備餐額度，剩餘 {rem} 次）")
                v_msg = make_voice_bubble(ans)
                if v_msg:
                    msgs.append(v_msg)
        else:
            ans = core.chat_with_chef(uid, txt)
            msgs = split_into_bubbles(ans)
            v_msg = make_voice_bubble(ans)
            if v_msg:
                msgs.append(v_msg)

        if msgs:
            msgs[-1].quick_reply = build_chef_quick_reply()
        line_api.reply_message_with_http_info(ReplyMessageRequest(reply_token=event.reply_token, messages=msgs))
