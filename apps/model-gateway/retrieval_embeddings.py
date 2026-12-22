"""隔离的长驻本地编码器。每行一次请求，关闭管道即退出。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway.embedding import get_engine
from gateway.local_parsing import offline

if __name__ == "__main__":
    sys.addaudithook(offline)
    for line in sys.stdin.buffer:
        texts = json.loads(line)
        if not 1 <= len(texts) <= 32 or any(len(t) > 512 for t in texts):
            raise ValueError()
        result = get_engine().embed(texts)
        if [s["source"] for s in result["segments"]] != list(range(len(texts))):
            raise ValueError()
        print(json.dumps([result["version"], result["vectors"]], allow_nan=False), flush=True)
        del result, texts, line
