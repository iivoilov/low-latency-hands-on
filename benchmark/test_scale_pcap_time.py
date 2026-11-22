import struct
import unittest

from scale_pcap_time import scale_records


def fixture(times):
    data = struct.pack('<IHHIIII', 0xa1b23c4d, 2, 4, 0, 0, 65535, 101)
    for i, time in enumerate(times):
        frame = bytes([i + 1]) * (28 + i)
        data += struct.pack('<IIII', *divmod(time, 1_000_000_000), len(frame), len(frame)) + frame
    return data


class ReplaySpeedTests(unittest.TestCase):
    def test_speed_changes_only_record_times_preserving_origin_and_order(self):
        source = fixture([7_000_000_000, 7_000_000_107, 9_300_000_000])
        _, base = scale_records(source, 1)
        self.assertEqual(scale_records(source, 1)[0], source)
        for speed in [2, 5, 10]:
            scaled, evidence = scale_records(source, speed)
            self.assertEqual(len(scaled), len(source))
            self.assertEqual(evidence['packets'], 3)
            self.assertEqual(evidence['ordered_frames_sha256'], base['ordered_frames_sha256'])
            self.assertEqual(evidence['duration_ns'], 2_300_000_000 // speed)
            offset = 24
            for old in [7_000_000_000, 7_000_000_107, 9_300_000_000]:
                sec, ns, size, _ = struct.unpack_from('<IIII', scaled, offset)
                self.assertEqual(sec * 1_000_000_000 + ns, 7_000_000_000 + (old - 7_000_000_000) // speed)
                self.assertEqual(source[offset + 8:offset + 16 + size], scaled[offset + 8:offset + 16 + size])
                offset += 16 + size

    def test_rejects_invalid_speed_and_capture(self):
        source = fixture([0, 100])
        for speed in [0, -1, 101, float('nan'), float('inf'), True]:
            with self.assertRaises(ValueError):
                scale_records(source, speed)
        for bad in [source[:-1], source[:28], source[:24], fixture([100, 0]), b'not pcap']:
            with self.assertRaises(ValueError):
                scale_records(bad, 2)

    def test_decimal_speed_is_an_exact_rational_timestamp_scale(self):
        source = fixture([0, 107, 23_215_546_000])
        scaled, evidence = scale_records(source, '10.05')
        self.assertEqual(evidence['duration_ns'], 23_215_546_000 * 20 // 201)
        self.assertEqual(evidence['packets'], 3)
        self.assertEqual(evidence['ordered_frames_sha256'], scale_records(source, 1)[1]['ordered_frames_sha256'])
        offset = 24
        for old in [0, 107, 23_215_546_000]:
            sec, ns, size, _ = struct.unpack_from('<IIII', scaled, offset)
            self.assertEqual(sec * 1_000_000_000 + ns, old * 20 // 201)
            offset += 16 + size


if __name__ == '__main__':
    unittest.main()
