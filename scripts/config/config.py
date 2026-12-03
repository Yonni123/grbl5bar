import json
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "config.json"

def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

CONFIG = load_config()

# Translate paths to absolute paths relative to the config file
for section in CONFIG.values():
    for key, value in section.items():
        if isinstance(value, str) and (value.startswith("../") or value.startswith("./")):
            section[key] = str((CONFIG_PATH.parent / value).resolve())
    