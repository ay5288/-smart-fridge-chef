import os
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from linebot.v3.exceptions import InvalidSignatureError
import chef_core as core
from line_bot import handler

app = FastAPI()
app.mount("/static", StaticFiles(directory="."), name="static")

ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "CHEF8888")

class RecipeWebReq(BaseModel):
    ingredients: str
    cookware: str = "平底鍋與電鍋"
    goal: str = "15分鐘快手清庫存"

@app.api_route("/", methods=["GET", "HEAD"])
@app.api_route("/chef", methods=["GET", "HEAD"])
async def page_chef():
    return FileResponse("chef.html")

@app.post("/api/cook")
async def api_cook(req: RecipeWebReq):
    prompt = f"冰箱現有食材：{req.ingredients}\n可用廚具：{req.cookware}\n料理目標：{req.goal}"
    ans = core.call_gemini_text(prompt)
    return {"recipe": ans}

@app.get("/admin/gen_code")
async def admin_gen(secret: str, credits: int = 3):
    if secret != ADMIN_SECRET:
        raise HTTPException(status_code=401, detail="密碼錯誤")
    code = core.create_vip_code(credits)
    return {"vip_code": code, "credits": credits}

@app.post("/callback")
async def callback(request: Request):
    sig = request.headers.get("X-Line-Signature", "")
    body = await request.body()
    try:
        handler.handle(body.decode("utf-8"), sig)
    except InvalidSignatureError:
        raise HTTPException(status_code=400, detail="Invalid signature")
    return "OK"

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 10000))
    uvicorn.run(app, host="0.0.0.0", port=port)
