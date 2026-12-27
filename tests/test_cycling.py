import unittest

from antbridge.protocol import CyclingData, Revolutions, power_packet


class CyclingTests(unittest.TestCase):
    def test_combined_measurement(self):
        data = CyclingData()
        for line in [b"power 59", b"rpm 60", b"speed 8420"]:
            data.ingest(line, 0)
        data.current(0, 3, 2105)
        watts, wheel, crank, *_ = data.current(1, 3, 2105)
        self.assertEqual(power_packet(watts, wheel, crank),
                         bytes.fromhex("30003b00 04000000 0008 0100 0004"))
        self.assertEqual(power_packet(0, crank=crank)[0], 32)
        self.assertEqual(power_packet(0, wheel=wheel)[0], 16)

    def test_independent_expiry_and_fallback(self):
        data = CyclingData()
        for line in [b"power 0", b"rpm 0", b"speed 0"]:
            data.ingest(line, 0)
        for line in [b"trainer_power 50", b"trainer_rpm 70", b"speed 65535",
                     b"rpm 255", b"power -1", b"trainer_power 4095", b"bad", b"\xff"]:
            data.ingest(line, 2)
        self.assertEqual(data.current(2, 3, 2105)[:5], (0, (0, 0), (0, 0), 0, 0))
        self.assertEqual(data.current(3, 3, 2105)[:5], (50, None, (1, 2926), None, 70))
        self.assertEqual(data.current(5, 3, 2105)[:5], (None,) * 5)

    def test_rollover_and_gap(self):
        crank = Revolutions(1024, 16)
        crank.count = 65535
        crank.advance(63, 1, 3)
        self.assertEqual(crank.advance(64, 1, 3), (0, 0))
        self.assertEqual(crank.advance(100, 1, 3), (0, 0))
        self.assertEqual(crank.advance(101, 0, 3), (0, 0))


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_receiver_retries_and_invalidates_old_data(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from antbridge import __main__ as bridge

        data = CyclingData()
        data.ingest(b"power 73", 0)
        reader = AsyncMock(side_effect=[RuntimeError("USB lost"), asyncio.CancelledError])
        with patch.object(bridge, "read_worker", reader), patch.object(asyncio, "sleep") as delay:
            with self.assertLogs("antbridge", level="WARNING"):
                with self.assertRaises(asyncio.CancelledError):
                    await bridge.receive(None, data)
            delay.assert_awaited_once_with(5)
            self.assertEqual(reader.await_count, 2)
            self.assertIsNone(data.current(1, 3, 2105)[0])

    async def test_ble_resubscription(self):
        from unittest.mock import patch
        from antbridge.ble import BlueZPower, Characteristic

        bridge = BlueZPower("hci0", "Pi ANT Power")
        char = bridge.measurement
        self.assertEqual(bridge.chars[1][1].Value, bytes.fromhex("0c000000"))
        with patch.object(Characteristic, "emit_properties_changed") as emit:
            char.StartNotify()
            char.StopNotify()
            emit.reset_mock()
            char.publish(33)
            emit.assert_not_called()
            char.StartNotify()
            char.publish(59, (4, 2048), (1, 1024))
            emit.assert_called_with({"Value": power_packet(59, (4, 2048), (1, 1024))})
