"""RadioHA asks a node for its sensor list when a report belongs to one it does not hold."""
import asyncio
import base64
from dataclasses import replace
import unittest

import loader  # noqa: F401
from radioha import lorawan_esphome
from radioha.lorawan_join import _crypt_data, _data_mic
import test_lorawan_join as base
from test_lorawan_join import DEV_EUI, GATEWAY, request

HELD, OTHER = bytes.fromhex("aabbccdd"), bytes.fromhex("11223344")


class ListRequestTest(unittest.IsolatedAsyncioTestCase):
    asyncSetUp, asyncTearDown = base.JoinTests.asyncSetUp, base.JoinTests.asyncTearDown
    build_manager, approve = base.JoinTests.build_manager, base.JoinTests.approve

    async def node(self, schema):
        self.manager.observe(GATEWAY, request(1))
        await self.approve()
        await asyncio.gather(*self.manager._tasks)
        self.manager.node_schema = lambda dev_eui: schema
        session = self.saved["devices"][DEV_EUI]["offered"]
        address, nwk, app = session["address"].to_bytes(4, "little"), bytes.fromhex(session["nwk_key"]), bytes.fromhex(session["app_key"])

        async def uplink(counter, port, payload, wait=60):
            """Send a message; return the application part of the answer as (port, payload), or None."""
            body = (b"\x40" + address + b"\x00" + counter.to_bytes(2, "little") + bytes([port])
                    + _crypt_data(app, payload, address, counter, 0))
            self.clock.now += wait
            sent = len(self.sent)
            self.manager.observe(GATEWAY, replace(request(1), payload=body + _data_mic(nwk, body, counter, 0)))
            await asyncio.gather(*self.manager._tasks)
            if len(self.sent) == sent:
                return None
            down = base64.b64decode(self.sent[-1][2]["data"])
            start = 8 + (down[5] & 15)
            if len(down) <= start + 4:
                return None
            return down[start], _crypt_data(app, down[start + 1:-4], address, int.from_bytes(down[6:8], "little"), 1)

        return uplink

    async def test_asks_when_the_list_is_missing_or_another_one(self):
        for schema in (None, OTHER.hex()):
            with self.subTest(schema=schema):
                await self.asyncSetUp()
                uplink = await self.node(schema)
                self.assertEqual(await uplink(0, 202, b"\x00\x01" + HELD + b"\x01"),
                                 (lorawan_esphome.CATALOG_PORT, lorawan_esphome.LIST_REQUEST))

    async def test_silent_when_the_list_is_held(self):
        uplink = await self.node(HELD.hex())
        self.assertIsNone(await uplink(0, 202, b"\x00\x01" + HELD + b"\x01"))

    async def test_later_fragments_and_other_ports_do_not_ask(self):
        uplink = await self.node(None)
        self.assertIsNone(await uplink(0, 202, b"\x01\x02" + HELD + b"\x01"))
        self.assertIsNone(await uplink(1, 201, b"\x00\x01" + HELD + b"\x01"))

    async def test_asks_again_only_after_a_pause(self):
        uplink = await self.node(None)
        report = b"\x00\x01" + HELD + b"\x01"
        self.assertIsNotNone(await uplink(0, 202, report))
        self.assertIsNone(await uplink(1, 202, report, wait=10))
        self.assertIsNotNone(await uplink(2, 202, report, wait=900))


if __name__ == "__main__":
    unittest.main()
