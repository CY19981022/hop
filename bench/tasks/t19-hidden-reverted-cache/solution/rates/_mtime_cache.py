"""Cache a JSON file, re-reading it only when its mtime changes."""

import json
import os


class MtimeCache:
    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._data = None

    def get(self):
        mtime = os.stat(self.path).st_mtime_ns
        if mtime != self._mtime:
            with open(self.path, encoding="utf-8") as f:
                self._data = json.load(f)
            self._mtime = mtime
        return self._data
