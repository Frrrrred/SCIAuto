"""Project-local results belonging to a particular resource and conversation."""
import json
from workbench import turns
from workbench.plot_data import DataError

DATASET="data:seaborn-data"
AUDIO=("software:faster-whisper","data:whisper")

def audio_resource(key):
    if key not in AUDIO:
        raise DataError("此资源不提供本机音频转录")
    return key

def latest_dataset(db,chat):
    if not turns.exists(db,"catalogue_datasets"):return None
    row=db.execute("SELECT result FROM catalogue_datasets WHERE chat=?",(chat,)).fetchone()
    return json.loads(row[0]) if row else None

def save_dataset(db,chat,result):
    db.execute("CREATE TABLE IF NOT EXISTS catalogue_datasets(chat TEXT PRIMARY KEY REFERENCES chats(id), result TEXT NOT NULL)")
    db.execute("INSERT OR REPLACE INTO catalogue_datasets VALUES(?,?)",(chat,json.dumps(result,ensure_ascii=False)))
