import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from dpcli.util import append_jsonl, read_json, read_jsonl, write_json  # noqa: E402


class AppendJsonl(unittest.TestCase):
    def test_after_torn_write_next_record_stays_valid(self):
        # a write cut short (disk full) leaves a line without "\n"; the next record must not glue onto it
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "events.jsonl"
            p.write_text('{"a": 1}\n{"t": "x", "ev"')
            append_jsonl(p, {"b": 2})
            self.assertEqual(read_jsonl(p), [{"a": 1}, {"b": 2}])


class WriteJson(unittest.TestCase):
    def test_reader_never_sees_a_half_written_card(self):
        # write_text truncated the card in place: `task show` during `task set` read "" -> invalid JSON
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "AA-1.json"
            write_json(p, {"v": 1})
            with open(p) as reader:
                write_json(p, {"v": 2})
                self.assertEqual(reader.read(), '{\n  "v": 1\n}\n')  # the old file stays whole for its reader
            self.assertEqual(read_json(p), {"v": 2})
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ["AA-1.json"])


if __name__ == "__main__":
    unittest.main()
