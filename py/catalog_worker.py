"""Keep the in-memory SQLite connection on one worker thread."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tagforge-catalog")


async def run(function, *args):
    return await asyncio.get_running_loop().run_in_executor(_executor, function, *args)
