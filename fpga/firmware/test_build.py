"""Host-only packer checks, independent of the cross compiler."""
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

import package as fw


CFG = dict(IMEM_BASE_ADDR=0x10000, DMEM_BASE_ADDR=0x50000, IMEM_SIZE_BYTES=65536,
           DMEM_SIZE_BYTES=262144, SERIAL_ADDR=0x20000000, EXIT_ADDR=0x20000100,
           BOOT_PC=0x10180, FREQ_MHZ=50)
SYMBOLS = dict(_sp=0x80040, __bss_start=0x50020, __bss_end=0x50040,
               __stack_size=65536, __heap_size=131072, core_inputs=0x50004)


def image():
    ident = b"\x7fELF\x02\x01\x01"
    header = fw.ELF.pack(ident, 2, 243, 1, 0x10180, 64, 0, 4, 64, 56, 2, 0, 0, 0)
    code = fw.PHDR.pack(1, 5, 176, 0x10000, 0x10000, 400, 400, 16)
    data = fw.PHDR.pack(1, 6, 576, 0x50000, 0x11000, 32, 0x30040, 16)
    return header + code + data + bytes([42]) * 400 + bytes(range(32))


class Firmware(unittest.TestCase):
    def test_inventory(self):
        cases = fw.select("all", "all", "all", False, True)
        self.assertEqual({c["benchmark"] for c in cases}, fw.BASELINE | {"coremark"})
        self.assertFalse(any(c["unsupported"] for c in cases))
        self.assertEqual(len(cases), 2 + len(fw.BASELINE) + 3)
        self.assertEqual(len(set(c["id"] for c in cases)), len(cases))
        self.assertEqual([c["diagnostic"] for c in cases], [0]*21 + [1]*3)
        self.assertEqual([c["seeds"] for c in cases[:2]], list(fw.SEEDS.values()))
        self.assertEqual([c["iterations"] for c in cases[:2]], [0, 0])
        for c in cases[2:21]:
            self.assertEqual(c["warmup"], 1)
            self.assertEqual(c["iterations"], 11 if c["benchmark"] == "huffbench" else 1)
        self.assertEqual([c["benchmark"] for c in cases[-3:]],
                         ["coremark", "matmult-int", "coremark"])

    def test_filters(self):
        self.assertEqual(len(fw.select("coremark", "all", "all", True, False)), 2)
        self.assertEqual(len(fw.select("all", "coremark", "all", True, False)), 2)
        self.assertEqual(len(fw.select("all", "all", "coremark/validation", True, False)), 1)
        self.assertEqual(len(fw.select("all", "matmult-int", "all", False, False)), 1)
        with self.assertRaises(ValueError):
            fw.select("coremark", "matmult-int", "all", False, False)

    def test_reuse_and_compact_bss(self):
        cases = fw.select("coremark", "all", "all", False, False)
        with patch.object(fw, "build_image", return_value=(image(), SYMBOLS)) as build:
            segments, payload = fw.package(cases, Path("."), None, CFG)
            build.assert_called_once()
        self.assertEqual(len(payload), 400 + 32 + 20)
        self.assertEqual(len(segments), 8)
        self.assertNotEqual(cases[0]["sha256"], cases[1]["sha256"])
        for case in cases:
            self.assertEqual(case["unsupported"], "")
            self.assertEqual(case["bss"], 32)
            self.assertEqual(case["dmem"], 0x30040)
            self.assertEqual(case["segments"][1]["paddr"], 0x11000)
            self.assertEqual(case["segments"][1]["offset"], 0)
            seed = case["segments"][2]
            self.assertEqual(seed["offset"], 4)
            self.assertEqual(struct.unpack_from("<5I", payload, seed["payload_offset"]),
                             (*case["seeds"], 0, 0))

    def test_oversize_and_no_silent_drop(self):
        cases = fw.select("embench", "all", "all", False, False)[:2]
        with patch.object(fw, "build_image", side_effect=[ValueError("compile_error"), (image(), SYMBOLS)]):
            segments, payload = fw.package(cases, Path("."), None, dict(CFG, DMEM_SIZE_BYTES=196608))
        self.assertEqual([c["unsupported"] for c in cases], ["compile_error", "DMEM_short_64_bytes"])
        self.assertEqual((segments, payload), ([], b""))
        self.assertEqual(fw.capacity_error(dict(imem=65539, dmem=20), CFG), "IMEM_short_3_bytes")

    def test_bad_elf(self):
        for offset, fmt, value in [
            (0, "B", 0), (4, "B", 1), (5, "B", 2), (18, "H", 62), (48, "I", 5),
            (24, "Q", 0x10184), (32, "Q", 2**64-1), (54, "H", 32), (56, "H", 0),
            (64, "I", 3), (68, "I", 7), (72, "Q", 2**64-1), (80, "Q", 0x10004),
            (88, "Q", 2**32-1), (96, "Q", 401), (112, "Q", 3),
            (136, "Q", 0x20000000), (136, "Q", 0x10000), (160, "Q", 2**64-1)
        ]:
            with self.subTest(offset=offset, value=value):
                bad = bytearray(image())
                struct.pack_into("<" + fmt, bad, offset, value)
                with self.assertRaises(ValueError):
                    fw.parse_image(bad, SYMBOLS, CFG)
        with self.assertRaises(ValueError):
            fw.parse_image(image()[:-1], SYMBOLS, CFG)
        with self.assertRaises(ValueError):
            fw.parse_image(image(), dict(SYMBOLS, _sp=0x80038), CFG)

    def test_load_overlap(self):
        elf = bytearray(image())
        # Both PT_LOADs must remain wholly within their own bank, even
        # when the duplicated ranges would otherwise satisfy permissions.
        elf[120:176] = elf[64:120]
        with self.assertRaisesRegex(ValueError, "overlapping_PT_LOAD"):
            fw.parse_image(elf, SYMBOLS, CFG)

    def test_input_bounds(self):
        case = fw.select("coremark", "all", "all", True, False)[0]
        records, _ = fw.parse_image(image(), SYMBOLS, CFG)
        for address in (0x10000, 0x50003, 0x50010, 0x50020):
            with self.subTest(address=address), self.assertRaises(ValueError):
                fw.inputs(records, address, case)


if __name__ == "__main__":
    unittest.main()
