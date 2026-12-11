import asyncio
import sys


def loop_factory(use_subprocess: bool = False):
    return asyncio.SelectorEventLoop if sys.platform == "win32" else asyncio.new_event_loop
