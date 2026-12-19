"""Smoke test run as a child with native stdin and stdout, no browser or account."""
import asyncio
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from chrome_link import Port
from quark import QuarkPanFileManager
from quark_login import QuarkError


async def main():
    port = Port()
    client = QuarkPanFileManager(bridge=port)
    rows = await client.list_folder()
    with tempfile.TemporaryDirectory() as tmp:
        count = await client.download_items(rows, tmp, lambda *_:None)
        assert count == 1
        assert (Path(tmp)/'demo.bin').read_bytes() == b'*' * (2*1024*1024+17)
    try:
        await asyncio.to_thread(port.call, 'disconnect')
    except QuarkError:
        assert port.closed.is_set()
    else:
        raise AssertionError('Disconnect was not detected')


asyncio.run(main())
