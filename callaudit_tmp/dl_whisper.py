# -*- coding: utf-8 -*-
"""Download faster-whisper large-v3 (CTranslate2) fully local to D:\ollama\models."""
import sys
from huggingface_hub import snapshot_download
target = r"D:\ollama\models\faster-whisper-large-v3"
path = snapshot_download(repo_id="Systran/faster-whisper-large-v3", local_dir=target,
                         max_workers=4)
print("DONE", path, flush=True)
