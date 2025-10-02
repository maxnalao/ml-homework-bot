import os, re, joblib
from typing import Optional, Dict, Any, List
from datetime import datetime
from sklearn.pipeline import Pipeline
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.svm import LinearSVC
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report

BASE_DIR   = os.path.dirname(__file__)
MODEL_DIR  = os.path.join(BASE_DIR, "models")
DATA_DIR   = os.path.join(BASE_DIR, "data")
MODEL_PATH = os.path.join(MODEL_DIR, "subject_clf.pkl")

os.makedirs(MODEL_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)

SUBJECT_ALIASES = {
    "คณิต": "Mathematics", "คณิตศาสตร์": "Mathematics", "math": "Mathematics",
    "อังกฤษ": "English", "eng": "English",
    "วิทย์": "Science", "วิทยาศาสตร์": "Science",
    "ฟิสิกส์": "Physics", "เคมี": "Chemistry", "ชีวะ": "Biology",
    "ไทย": "Thai", "history": "History", "ประวัติ": "History",
}
SUBJECT_PATTERN = re.compile(
    r"|".join(sorted(map(re.escape, SUBJECT_ALIASES.keys()), key=len, reverse=True)),
    re.IGNORECASE,
)

def build_pipeline() -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(3,5), min_df=1)),
        ("clf",   LinearSVC()),
    ])

def normalize_subject(s: str) -> str:
    return SUBJECT_ALIASES.get(s.lower(), s)

def extract_subject_regex(text: str) -> Optional[str]:
    m = SUBJECT_PATTERN.search(text)
    return normalize_subject(m.group(0)) if m else None

def save_model(pipe: Pipeline):
    joblib.dump(pipe, MODEL_PATH)

def load_model() -> Optional[Pipeline]:
    return joblib.load(MODEL_PATH) if os.path.exists(MODEL_PATH) else None

def train_subject(items: List[Dict[str,str]]) -> Dict[str, Any]:
    texts  = [it["text"] for it in items]
    labels = [normalize_subject(it["subject"]) for it in items]
    Xtr, Xte, ytr, yte = train_test_split(texts, labels, test_size=0.2, random_state=42, stratify=labels)
    pipe = build_pipeline().fit(Xtr, ytr)
    yhat = pipe.predict(Xte)
    report = classification_report(yte, yhat, output_dict=True)
    save_model(pipe)
    return {"n_train": len(Xtr), "n_test": len(Xte), "report": report, "model_path": MODEL_PATH}
