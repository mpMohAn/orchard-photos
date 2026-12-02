import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageOps

from server import face_matching
from server.faces import FaceEncoder
from server.scanner import scaled
from tools.recognition.crops import compare, encode_path, source_image


class Detector:
    def __init__(self):
        self.inputs = []
        self.values = {}
        target = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                           [41.5493, 92.3655], [70.7299, 92.2041]])
        for stride in (8, 16, 32):
            count = (640 // stride) ** 2
            for name, dimensions in (('cls', 1), ('obj', 1), ('bbox', 4), ('kps', 10)):
                self.values[f'{name}_{stride}'] = np.zeros((1, count, dimensions), np.float32)
        self.values['cls_8'][0, 0] = self.values['obj_8'][0, 0] = 1
        self.values['bbox_8'][0, 0] = [12.5, 12.5, np.log(10), np.log(10)]
        self.values['kps_8'][0, 0] = ((target + [50, 30]) / 8).reshape(-1)

    def get_inputs(self):
        return [type('Input', (), {'name': 'input'})]

    def get_outputs(self):
        return [type('Output', (), {'name': name}) for name in self.values]

    def run(self, _, inputs):
        self.inputs.append(inputs['input'].copy())
        return list(self.values.values())


class Recognizer:
    def __init__(self):
        self.inputs = []

    def get_inputs(self):
        return [type('Input', (), {'name': 'input'})]

    def run(self, _, inputs):
        self.inputs.append(inputs['input'].copy())
        return [np.eye(1, 128, dtype=np.float32)]


class CropTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.encoder = FaceEncoder(self.root)
        self.encoder.detector = Detector()
        self.encoder.recognizer = Recognizer()

    def texture(self, size=(1280, 800)):
        y, x = np.indices((size[1], size[0]))
        return Image.fromarray(np.stack(((x % 4 < 2) * 255, (y % 4 < 2) * 255,
                                        (x + y) % 256), axis=-1).astype('uint8'))

    def test_default_pixels_match_explicit_detection_source(self):
        image = self.texture()
        detection = scaled(image.copy(), 640).convert('RGB')
        original = self.encoder.encode(image.copy())
        explicit = self.encoder.encode(image.copy(), alignment_source=detection)
        np.testing.assert_array_equal(self.encoder.recognizer.inputs[0], self.encoder.recognizer.inputs[1])
        self.assertEqual(original[0][1:], explicit[0][1:])

    def test_more_detail_changes_crop_without_changing_detection_or_original(self):
        image = self.texture()
        path = self.root / 'texture.png'
        image.save(path)
        before = hashlib.sha256(path.read_bytes()).digest()
        current = encode_path(self.encoder, path, 'current', 24_000_000)
        high = encode_path(self.encoder, path, 'original', 24_000_000)
        np.testing.assert_array_equal(*self.encoder.detector.inputs)
        self.assertEqual(current[0][1], high[0][1])
        self.assertGreater(np.abs(self.encoder.recognizer.inputs[0] - self.encoder.recognizer.inputs[1]).mean(), 5)
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)

    def test_all_exif_orientations_use_upright_source_and_identical_detector(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                path = self.root / f'{orientation}.jpg'
                image = self.texture((800, 480))
                exif = Image.Exif()
                exif[274] = orientation
                image.save(path, exif=exif)
                with source_image(path, 'original', 24_000_000) as source, Image.open(path) as raw:
                    expected = ImageOps.exif_transpose(raw).convert('RGB')
                    np.testing.assert_array_equal(source, expected)
                start = len(self.encoder.detector.inputs)
                for mode in ('current', 'draft', 'original'):
                    encode_path(self.encoder, path, mode, 24_000_000)
                for actual in self.encoder.detector.inputs[start + 1:]:
                    np.testing.assert_array_equal(self.encoder.detector.inputs[start], actual)

    def test_nonuniform_rounding_maps_each_axis(self):
        path = self.root / 'odd.png'
        self.texture((1279, 799)).save(path)
        encode_path(self.encoder, path, 'original', 24_000_000)
        self.assertEqual(self.encoder.recognizer.inputs[-1].shape, (1, 3, 112, 112))
        self.assertTrue(np.isfinite(self.encoder.recognizer.inputs[-1]).all())

    def test_budget_refused_before_decode(self):
        path = self.root / 'large.png'
        self.texture().save(path)
        with self.assertRaises(ValueError):
            with source_image(path, 'original', 100):
                self.fail('Over-budget image was decoded')

    def test_cancellation_still_prevents_recognition(self):
        with self.assertRaises(face_matching.Cancelled):
            self.encoder.encode(self.texture(), cancelled=lambda: True, alignment_source=self.texture())
        self.assertFalse(self.encoder.recognizer.inputs)

    def test_comparison_reports_held_out_pairs_without_writing_private_data(self):
        items = []
        for index, (split, identity) in enumerate((('enrollment', 'a'), ('evaluation', 'a'), ('evaluation', 'unknown'))):
            path = self.root / f'{index}.png'
            Image.new('RGB', (320, 320), (index * 40, 30, 90)).save(path)
            items.append({'id': str(index), 'path': path.name, 'split': split,
                          'faces': [{'box': [.1875, .1875, .4375, .4375], 'identity': identity}]})
        truth = {'version': 1, 'enrolled': ['a'], 'images': items}
        with patch('tools.recognition.crops.MODELS', ()), patch('tools.recognition.crops.FaceEncoder', return_value=self.encoder):
            with patch.object(self.encoder, 'load'):
                result = compare(truth, self.root / 'truth.json', self.root, repeats=1)
        for value in result['modes'].values():
            self.assertEqual(value['matchedBoxes'], 3)
            self.assertEqual(value['genuineCosine']['count'], 1)
            self.assertEqual(value['impostorCosine']['count'], 1)
        self.assertNotIn(str(self.root), str(result))
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_symlink_escape_refused_before_loading_models(self):
        with tempfile.TemporaryDirectory() as outside:
            path = Path(outside) / 'outside.png'
            Image.new('RGB', (20, 20)).save(path)
            (self.root / 'link.png').symlink_to(path)
            truth = {'version': 1, 'enrolled': [], 'images': [
                {'id': '1', 'split': 'evaluation', 'path': 'link.png', 'faces': []}]}
            with patch('tools.recognition.crops.FaceEncoder') as factory, self.assertRaises(ValueError):
                compare(truth, self.root / 'truth.json', self.root)
            factory.assert_not_called()
