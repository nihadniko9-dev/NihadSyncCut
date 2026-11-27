from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from media import Clip
from sync import place


class SyncPlacementTest(unittest.TestCase):
    def test_two_recordings_are_compared_and_synced(self):
        for automatic in (False, True):
            with self.subTest(automatic=automatic):
                sound = Clip(Path('recorder.wav'), 0, 'Recorder', 'master', '', 0, '', 0, 1, duration=12)
                camera = Clip(Path('picture.mov'), int(not automatic), 'Camera', 'camera', '', 0, '', 1, 2, duration=8)

                with patch('sync.match', return_value=(1.8, .95, None)) as compare:
                    edges = place([camera, sound], False, Fraction(25), lambda message: None, automatic=automatic)

                compare.assert_called_once_with(sound, camera)
                self.assertEqual(edges, [(1, 2, 1.8, .95)])
                self.assertEqual(camera.start, 1.8)
                self.assertEqual(camera.method, 'Waveform')


if __name__ == '__main__':
    unittest.main()
