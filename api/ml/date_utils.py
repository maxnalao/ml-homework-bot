from datetime import datetime
import dateparser, re

DATEPARSER_SETTINGS = {
    "PREFER_DATES_FROM": "future",
    "RELATIVE_BASE": datetime.now(),
    "PREFER_DAY_OF_MONTH": "first",
    "TIMEZONE": "Asia/Bangkok",
    "RETURN_AS_TIMEZONE_AWARE": False,
    "LANGUAGE_DETECTION_CONFIDENCE_THRESHOLD": 0.0,
}

HINT = re.compile("|".join(["วันนี้","พรุ่งนี้","มะรืนนี้","ศุกร์นี้","เสาร์นี้","อาทิตย์นี้",
                            "ส่ง","ครบกำหนด","เดดไลน์","ก่อน","วัน","เดือน","ปี","เวลา"]))

def parse_due_date(text: str):
    srch = dateparser.search.search_dates(text, settings=DATEPARSER_SETTINGS, languages=["th","en"]) if hasattr(dateparser, "search") else None
    if srch:
        for _, dt in srch:
            if dt.year >= 2000:
                return dt
    return None

def strip_title(text: str):
    # ตัดตั้งแต่คำใบ้วัน/เวลาขึ้นไปเป็นหัวข้อสั้น ๆ
    m = HINT.search(text)
    t = text[:m.start()].strip() if m else text.strip()
    return t.strip(" /,.-")
