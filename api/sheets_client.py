import os
import gspread
from google.oauth2.service_account import Credentials
from dotenv import load_dotenv
from datetime import datetime
import uuid

load_dotenv()

SCOPE = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SHEET_TITLE = os.getenv("GOOGLE_SHEET_TAB", "ตาราง1")  # ← เปลี่ยนชื่อแท็บตรงนี้หรือกำหนดใน .env

def get_client():
    cred_path = os.getenv("GOOGLE_SA_JSON", "./credentials.json")
    if not os.path.exists(cred_path):
        raise RuntimeError(f"Service Account key not found at {cred_path}")
    creds = Credentials.from_service_account_file(cred_path, scopes=SCOPE)
    return gspread.authorize(creds)

def open_sheet():
    sheet_id = os.getenv("GOOGLE_SHEET_ID")
    if not sheet_id:
        raise RuntimeError("Missing GOOGLE_SHEET_ID in .env")
    gc = get_client()
    sh = gc.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(SHEET_TITLE)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=SHEET_TITLE, rows=100, cols=10)
        ws.append_row(["id","line_user_id","subject","title","due_at","status","note"])
    return ws

def append_assignment(line_user_id: str, subject: str, title: str, due_at_iso: str, status="PENDING", note=""):
    ws = open_sheet()
    header = ws.row_values(1)
    expected = ["id","line_user_id","subject","title","due_at","status","note"]
    if header[:len(expected)] != expected:
        raise RuntimeError(f"Sheet header mismatch: {header} != {expected}")
    new_id = uuid.uuid4().hex[:8]
    ws.append_row([new_id, line_user_id, subject, title, due_at_iso, status, note])

def list_assignments():
    ws = open_sheet()
    return ws.get_all_records()
