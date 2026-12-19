import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("caption_chunks", ROOT/"youtube-study"/"scripts"/"caption_chunks.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)


class CaptionChunksTest(unittest.TestCase):
    def test_rolling_overlap_and_actual_repeat(self):
        vtt = """WEBVTT

00:00:00.000 --> 00:00:02.000
The knight said hello

00:00:01.000 --> 00:00:03.000
said hello then bowed.

00:00:03.000 --> 00:00:04.000
then bowed.
"""
        self.assertEqual([x["text"] for x in cc.parse(vtt)], ["The knight said hello", "then bowed.", "then bowed."])

    def test_srt_blank_after_timestamp_and_numeric_speech(self):
        srt = "1\n00:00:02,000 --> 00:00:04,000\n\n123\n\n2\n00:00:04,000 --> 00:00:05,000\nBye."
        got = list(cc.parse(srt, srt=True))
        self.assertEqual([x["text"] for x in got], ["123", "Bye."])
        self.assertEqual(got[0]["start"], 2.0)

    def test_vtt_notes_and_voice_label(self):
        vtt = "WEBVTT\n\nNOTE fake cue\n00:00:00.000 --> 00:00:02.000\nDo not read\n\n00:01.000 --> 00:02.000\n<v Jazz>A &amp; B.</v>"
        self.assertEqual([x["text"] for x in cc.parse(vtt)], ["[Jazz] A & B."])

    def test_chunk_keeps_cue_identity_and_boundaries(self):
        cues = [{"start": 0, "end": 2, "text": "This one"}, {"start": 2, "end": 3, "text": "Another one"}]
        self.assertEqual([x["start"] for x in cc.chunks(cues, 2)], [0, 2])
