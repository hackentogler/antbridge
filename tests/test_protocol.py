import struct
import unittest

from antbridge.protocol import LatestPower, power_packet, valid_power


class PowerTests(unittest.TestCase):
    def test_packets(self):
        self.assertEqual(power_packet(0), bytes.fromhex("00000000"))
        self.assertEqual(power_packet(98), bytes.fromhex("00006200"))
        self.assertEqual(power_packet(123), bytes.fromhex("00007b00"))
        self.assertEqual(struct.unpack("<Hh", power_packet(32767)), (0, 32767))

    def test_rejects_invalid(self):
        for value in (-1, 32768, 65535, None, True, 10.5, "98"):
            with self.subTest(value=value):
                self.assertFalse(valid_power(value))
                with self.assertRaises(ValueError):
                    power_packet(value)

    def test_staleness(self):
        power = LatestPower()
        self.assertIsNone(power.current(3, now=100))
        self.assertTrue(power.update(98, now=100))
        self.assertEqual(power.current(3, now=102.99), 98)
        self.assertIsNone(power.current(3, now=103))
        self.assertFalse(power.update(65535, now=104))
        self.assertIsNone(power.current(3, now=104))
        self.assertTrue(power.update(0, now=105))
        self.assertEqual(power.current(3, now=105), 0)

    def test_repeat_value_is_fresh(self):
        power = LatestPower()
        power.update(98, now=100)
        power.update(98, now=102)
        self.assertEqual(power.current(3, now=104), 98)


if __name__ == "__main__":
    unittest.main()
