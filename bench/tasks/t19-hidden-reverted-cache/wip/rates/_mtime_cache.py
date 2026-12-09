"""Cache a JSON file, re-reading it only when its mtime changes."""

import json
import os


class MtimeCache:
    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._data = None

    def get(self):
        # TODO: stat the file, reload when mtime differs from self._mtime
        raise NotImplementedError
