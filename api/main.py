import os, base64, hmac, hashlib, json, uuid, datetime, re
from pathlib import Path
from typing import Optional, List

from fastapi import FastAPI, Request, HTTPException
from dotenv import load_dotenv
import httpx
import gspread
from google.oauth2.service_account import Credentials
import dateparser

# ===== ENV =====
DOTENV_PATH = Path(__file__).with_name(".env")
load_dotenv(dotenv_path=DOTENV_PATH)

PORT = int(os.getenv("PORT", "8000"))
LINE_TOKEN = (os.getenv("LINE_CHANNEL_ACCESS_TOKEN") or "").strip()
LINE_SECRET = (os.getenv("LINE_CHANNEL_SECRET") or "").strip()
BYPASS_SIG = os.getenv("BYPASS_LINE_SIGNATURE", "1").strip() == "1"
SHEET_ID = (os.getenv("GOOGLE_SHEET_ID") or "").strip()
SA_JSON = (os.getenv("GOOGLE_SA_JSON") or "").strip()
N8N_WEBHOOK = (os.getenv("N8N_WEBHOOK_PROD") or "").strip()  # e.g. http://n8n:5678/webhook/homework-reminder
TZ = os.getenv("TZ", "Asia/Bangkok")

print(f"[BOOT] PORT={PORT} TOKEN={bool(LINE_TOKEN)} SECRET={bool(LINE_SECRET)} SHEET={bool(SHEET_ID)} N8N={bool(N8N_WEBHOOK)}")

REMIND_OFFSETS = [
    ("อีก 3 วัน", datetime.timedelta(days=3)),
    ("อีก 1 วัน", datetime.timedelta(days=1)),
    ("อีก 10 ชั่วโมง", datetime.timedelta(hours=10)),
    ("อีก 1 ชั่วโมง", datetime.timedelta(hours=1)),
    ("อีก 30 นาที", datetime.timedelta(minutes=30)),
    ("อีก 10 นาที", datetime.timedelta(minutes=10)),
]

# ===== Google Sheets =====
def _gs_client():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SA_JSON, scopes=scopes)
    return gspread.authorize(creds)

def _ws_assignments():
    gc = _gs_client()
    sh = gc.open_by_key(SHEET_ID)
    ws = sh.worksheet("assignments")
    return ws

def append_assignment(line_user_id: str, subject: str, title: str, due_iso: str) -> str:
    ws = _ws_assignments()
    new_id = str(uuid.uuid4())[:8]
    now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
    row = [new_id, line_user_id, subject, title, due_iso, "PENDING", "", now_iso, ""]
    ws.append_row(row, value_input_option="USER_ENTERED")
    return new_id

def list_assignments_for_user(line_user_id: str) -> List[dict]:
    ws = _ws_assignments()
    rows = ws.get_all_records()
    out = []
    for r in rows:
        if r.get("line_user_id") == line_user_id:
            out.append(r)
    return out

def mark_done(line_user_id: str, task_id: str) -> bool:
    ws = _ws_assignments()
    rows = ws.get_all_records()
    for idx, r in enumerate(rows, start=2):  # header อยู่แถว 1
        if r.get("line_user_id") == line_user_id and str(r.get("id")) == str(task_id):
            ws.update_cell(idx, 6, "DONE")  # status
            now_iso = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec="seconds")
            ws.update_cell(idx, 9, now_iso)  # completed_at
            return True
    return False

# ===== Helpers =====
def verify_line_signature(raw: bytes, sig: str) -> bool:
    if BYPASS_SIG:
        return True
    if not LINE_SECRET:
        return False
    mac = hmac.new(LINE_SECRET.encode("utf-8"), raw, hashlib.sha256).digest()
    expected = base64.b64encode(mac).decode("utf-8")
    return hmac.compare_digest(expected, sig or "")

async def line_reply(reply_token: str, text: str):
    if not LINE_TOKEN:
        print("[REPLY] missing LINE_TOKEN"); return
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(
            "https://api.line.me/v2/bot/message/reply",
            headers={"Authorization": f"Bearer {LINE_TOKEN}", "Content-Type": "application/json"},
            json={"replyToken": reply_token, "messages": [{"type": "text", "text": text}]},
        )
        print(f"[REPLY] status={r.status_code} body={r.text}")

async def send_to_n8n(line_user_id: str, message: str, remind_at_iso: str):
    if not N8N_WEBHOOK:
        print("[N8N] N8N_WEBHOOK_PROD not set"); return
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(N8N_WEBHOOK, json={
            "line_user_id": line_user_id,
            "message": message,
            "remind_at": remind_at_iso,
        })
        print(f"[N8N] status={r.status_code} body={r.text}")

def _now_bkk() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).astimezone()

def _normalize_time_th(text: str) -> str:
    """
    ปรับคำ/รูปแบบเวลาที่พบบ่อยในไทยให้ dateparser เข้าใจง่ายขึ้น
    - '01.00' -> '01:00'
    - ตัดคำ 'น.' / 'โมง' / 'เวลา'
    """
    s = (text or "").strip()
    s = re.sub(r"\s?น\.\s?$", "", s)          # ตัด 'น.' ท้ายเวลา
    s = s.replace("เวลา", "").strip()
    # 1 ทุ่ม/สองทุ่ม -> 19:00/20:00 แบบหยาบ ๆ
    s = s.replace("หนึ่งทุ่ม", "19:00").replace("สองทุ่ม", "20:00").replace("สามทุ่ม", "21:00")
    s = s.replace("สี่ทุ่ม", "22:00").replace("ห้าทุ่ม", "23:00").replace("เที่ยงคืน", "00:00")
    # 01.00 -> 01:00
    s = re.sub(r"(\d{1,2})\.(\d{2})(?!\d)", r"\1:\2", s)
    return s

def parse_datetime_natural(text: str) -> Optional[str]:
    """
    แปลงข้อความวันเวลาไทยให้เป็น ISO (มี timezone) อย่างเสถียร
    รองรับรูปแบบเช่น: 'วันนี้ 01.00', 'พรุ่งนี้ 9:30', 'ศุกร์ 21:00'
    """
    if not text:
        return None

    raw = _normalize_time_th(text)
    now_bkk = _now_bkk()

    settings = {
        "TIMEZONE": TZ,
        "RETURN_AS_TIMEZONE_AWARE": True,
        "PREFER_DATES_FROM": "future",
        "RELATIVE_BASE": now_bkk,   # อิงเวลาปัจจุบันกรุงเทพ
        "DATE_ORDER": "DMY",
    }

    dt = dateparser.parse(raw, languages=["th", "en"], settings=settings)

    # กรณีระบุแต่เวลา เช่น "01:00" + มีคำว่า วันนี้/พรุ่งนี้/ศุกร์ ฯลฯ
    if not dt:
        # เวลาอย่างเดียว -> ผูกกับ "วันนี้"
        m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", raw)
        if m:
            h, mm = int(m.group(1)), int(m.group(2))
            dt = now_bkk.replace(hour=h, minute=mm, second=0, microsecond=0)
            # ถ้าผ่านไปแล้วในวันนี้ ให้ขยับเป็นพรุ่งนี้ (ด้วย PREFER future)
            if dt <= now_bkk:
                dt = dt + datetime.timedelta(days=1)

    if not dt:
        return None

    return dt.astimezone().isoformat(timespec="seconds")

# ===== Pretty format helpers =====
def fmt_datetime(due_str: str) -> str:
    """แสดงเวลาอ่านง่าย เช่น '29/09/2025 16:32' (รองรับ ISO/คำไทย)"""
    dt = dateparser.parse(
        due_str,
        languages=["th", "en"],
        settings={
            "TIMEZONE": TZ,
            "RETURN_AS_TIMEZONE_AWARE": True,
            "PREFER_DATES_FROM": "future",
            "RELATIVE_BASE": _now_bkk(),
            "DATE_ORDER": "DMY",
        },
    )
    if not dt:
        return due_str or "-"
    return dt.astimezone().strftime("%d/%m/%Y %H:%M")

def start_of_week(dt: datetime.datetime) -> datetime.datetime:
    d0 = dt - datetime.timedelta(days=dt.weekday())  # จันทร์เป็นวันแรก
    return datetime.datetime(d0.year, d0.month, d0.day, tzinfo=dt.tzinfo)

def end_of_week(dt: datetime.datetime) -> datetime.datetime:
    sow = start_of_week(dt)
    return sow + datetime.timedelta(days=7)

def schedule_reminders(user_id: str, subject: str, title: str, due_iso: str):
    """คิวงานส่งเข้า n8n ตาม offset ต่างๆ (ข้ามเวลาที่เลยแล้ว)"""
    try:
        due_dt = datetime.datetime.fromisoformat(due_iso)
    except ValueError:
        tmp = dateparser.parse(
            due_iso,
            languages=["th", "en"],
            settings={"TIMEZONE": TZ, "RETURN_AS_TIMEZONE_AWARE": True, "RELATIVE_BASE": _now_bkk()},
        )
        if not tmp:
            print("[REMIND] cannot parse due_iso:", due_iso); return
        due_dt = tmp

    now = _now_bkk()
    for label, delta in REMIND_OFFSETS:
        remind_dt = due_dt - delta
        if remind_dt <= now + datetime.timedelta(seconds=2):
            continue
        remind_iso = remind_dt.astimezone().isoformat(timespec="seconds")
        msg_push = f"เตือนการบ้าน: {subject} - {title}\nครบกำหนด: {fmt_datetime(due_iso)}\n({label})"
        import asyncio
        asyncio.create_task(send_to_n8n(user_id, msg_push, remind_iso))

def fmt_item(r: dict) -> str:
    sid = str(r.get("id") or "").strip()
    id_part = f"#{sid} • " if sid else ""
    subj = (r.get("subject") or "-").strip()
    title = (r.get("title") or "-").strip()
    due = fmt_datetime(r.get("due_at") or "")
    return f"{id_part}{subj} • {title} • {due}"

# ===== App =====
app = FastAPI(title="HomeworkBot with Sheets + n8n")

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/version")
def version():
    return {"version": "polished-ui-2025-10-02-thai-time-fix"}

@app.post("/webhook/line")
async def webhook_line(request: Request):
    raw = await request.body()
    sig = request.headers.get("x-line-signature", "")
    if not verify_line_signature(raw, sig):
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = await request.json()
    except Exception:
        return {"ok": True}

    events = payload.get("events") or []
    for ev in events:
        try:
            if ev.get("type") != "message":
                continue
            msg = ev.get("message") or {}
            if msg.get("type") != "text":
                continue

            reply_token: Optional[str] = ev.get("replyToken")
            user_text = (msg.get("text") or "").strip()
            user_id = ev.get("source", {}).get("userId")
            t = user_text.lower()

            # 1) เพิ่มการบ้าน: "เพิ่ม คณิต บท 5 ส่ง วันนี้ 01.00"
            if t.startswith("เพิ่ม"):
                parts = user_text.split("ส่ง", 1)
                left = parts[0].replace("เพิ่ม", "", 1).strip()
                when_str = parts[1].strip() if len(parts) > 1 else ""

                tokens = left.split()
                subject = tokens[0] if tokens else ""
                title = " ".join(tokens[1:]) if len(tokens) > 1 else ""

                due_iso = parse_datetime_natural(when_str) or parse_datetime_natural(title)
                if not subject or not title or not due_iso:
                    await line_reply(
                        reply_token,
                        "กรุณาพิมพ์ในรูปแบบตัวอย่าง:\n"
                        "• เพิ่ม คณิต บท 5 ส่ง วันนี้ 01:00\n"
                        "หรือพิมพ์: คณิต|บท 5|วันนี้ 01:00"
                    )
                    continue

                task_id = append_assignment(user_id, subject, title, due_iso)
                schedule_reminders(user_id, subject, title, due_iso)

                await line_reply(
                    reply_token,
                    f"✨ บันทึกการบ้านเรียบร้อยแล้วค่ะ ✨\n"
                    f"รหัสงาน: #{task_id}\n"
                    f"📘 วิชา: {subject}\n"
                    f"📝 เรื่อง: {title}\n"
                    f"⏰ กำหนดส่ง: {fmt_datetime(due_iso)}\n"
                    f"📌 ระบบจะช่วยเตือนล่วงหน้าให้คุณอย่างเหมาะสมค่ะ"
                )
                continue

            # 1.1) ทางลัดแบบ pipe: "คณิต|บท 5|วันนี้ 01:00"
            if "|" in user_text:
                try:
                    subject, title, when_str = [x.strip() for x in user_text.split("|", 2)]
                    due_iso = parse_datetime_natural(when_str)
                    if not (subject and title and due_iso):
                        raise ValueError
                    task_id = append_assignment(user_id, subject, title, due_iso)
                    schedule_reminders(user_id, subject, title, due_iso)
                    await line_reply(
                        reply_token,
                        f"📌 เพิ่มการบ้านแล้วค่ะ\n"
                        f"#{task_id} • {subject} • {title}\n"
                        f"กำหนดส่ง: {fmt_datetime(due_iso)}"
                    )
                    continue
                except Exception:
                    pass

            # 2) ปิดงาน: "เสร็จ #abcd1234"
            if t.startswith("เสร็จ"):
                tid = user_text.replace("เสร็จ", "", 1).strip().lstrip("#")
                ok = mark_done(user_id, tid)
                await line_reply(
                    reply_token,
                    f"งาน #{tid} {'เสร็จเรียบร้อยแล้ว ✅' if ok else 'ไม่พบข้อมูล ❗'}"
                )
                continue

            # 3) ดูการบ้านสัปดาห์นี้
            if t in {"ดูการบ้าน", "รายการ", "list"}:
                items = list_assignments_for_user(user_id)
                now = _now_bkk()
                sow, eow = start_of_week(now), end_of_week(now)

                def _parse_due(r):
                    try:
                        return dateparser.parse(
                            r.get("due_at") or "",
                            languages=["th", "en"],
                            settings={"TIMEZONE": TZ, "RETURN_AS_TIMEZONE_AWARE": True, "RELATIVE_BASE": now},
                        )
                    except Exception:
                        return None

                pending_this_week = [
                    r for r in items
                    if (r.get("status") or "") != "DONE"
                    and (dt := _parse_due(r)) is not None
                    and sow <= dt < eow
                ]
                pending_this_week.sort(key=lambda r: _parse_due(r))
                lines = [fmt_item(r) for r in pending_this_week]
                msg = "📚 งานที่ยังไม่เสร็จในสัปดาห์นี้:\n" + ("\n".join(lines[:15]) if lines else "🎉 ไม่มีงานค้างค่ะ เก่งมากเลย!")
                await line_reply(reply_token, msg)
                continue

            # 4) สรุปรายสัปดาห์
            if t in {"สรุปรายสัปดาห์", "สรุป", "summary"}:
                items = list_assignments_for_user(user_id)
                now = _now_bkk()
                sow, eow = start_of_week(now), end_of_week(now)

                def  _parse_due(s: str):
                    try:
                        return dateparser.parse(
                            s or "",
                            languages=["th", "en"],
                            settings={ 
                                "TIMEZONE": TZ,
                                "RETURN_AS_TIMEZONE_AWARE": True,
                                "RELATIVE_BASE": now,
                                 },
                        )
                    except Exception:
                        return None

                week_items: list[tuple[dict, datetime.datetime]] = []
                for r in items:
                    due_dt = _parse_due(r.get("due_at"))
                    if due_dt and sow <= due_dt < eow:
                        week_items.append((r, due_dt))
                
                pending: list[tuple[dict, datetime.datetime]] = []
                done: list[tuple[dict, datetime.datetime]] = []

                for r, due_dt in week_items:
                    status = (r.get("status") or "").upper()
                    if status == "DONE" or due_dt < now:
                        done.append((r, due_dt))
                    else:
                        pending.append((r, due_dt))

                pending.sort(key=lambda x: x[1])
                done.sort(key=lambda x: x[1])

                def fmt_list(lst):  # ใช้วันที่แบบอ่านง่ายผ่าน fmt_item ที่คุณมีอยู่แล้ว
                    return "\n".join(fmt_item(r) for r, _ in lst) or "-"

                msg = (
                    "📊 รายงานสรุปประจำสัปดาห์นี้\n\n"
                    "🟡 งานที่ยังไม่เสร็จ:\n" + fmt_list(pending) + "\n\n"
                    "🟢 งานที่เสร็จแล้ว:\n" + fmt_list(done) + "\n\n"
                    "ขอเป็นกำลังใจให้ทำการบ้านเสร็จครบทุกวิชานะคะ ✨"
                )
                await line_reply(reply_token, msg)
                continue

            # 5) ทักทาย / ค่าเริ่มต้น
            if t in {"ping", "hello"}:
                await line_reply(reply_token, "pong 🟢")
            elif t in {"สวัสดี", "หวัดดี", "hi"}:
                await line_reply(
                    reply_token,
                    "สวัสดีค่ะ 🙏 ยินดีต้อนรับสู่ Homework Bot 📝\n"
                    "พิมพ์ \"เพิ่ม\" เพื่อบันทึกการบ้าน หรือ \"ดูการบ้าน\" เพื่อดูรายการค่ะ"
                )
            else:
                await line_reply(
                    reply_token,
                    "สวัสดีค่ะ 👋 ดิฉันคือผู้ช่วยบันทึกการบ้าน\n\n"
                    "📝 ตัวอย่างการเพิ่มงาน:\n"
                    "• เพิ่ม คณิต บท 5 ส่ง วันนี้ 01:00\n"
                    "• คณิต|บท 5|พรุ่งนี้ 21:00\n\n"
                    "คำสั่งเพิ่มเติม:\n• ดูการบ้าน\n• สรุปรายสัปดาห์\n• เสร็จ #รหัสงาน"
                )

        except Exception as e:
            print("[EVENT] exception:", repr(e))
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=PORT, reload=True)
