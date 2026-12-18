"""End-to-end pipeline tests using only the standard library test runner.

Run (PowerShell):  .\\scripts\\test.ps1
Run (any OS):      python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
SAMPLES = os.path.join(ROOT, "sample_data")

from solarpulse import analytics, storage  # noqa: E402
from solarpulse.detection import detect  # noqa: E402
from solarpulse.models import FileCategory  # noqa: E402
from solarpulse.pipeline import (  # noqa: E402
    process_api_response, process_bytes, process_file, verify_and_standardise,
)
from solarpulse.standardization import parse_number, suggest_mapping  # noqa: E402


def sample(name):
    return process_file(os.path.join(SAMPLES, name))


class DetectionTests(unittest.TestCase):
    def test_csv_detected(self):
        with open(os.path.join(SAMPLES, "solar_readings.csv"), "rb") as fh:
            result = detect("solar_readings.csv", fh.read())
        self.assertEqual(result.detected_format, "csv")
        self.assertTrue(result.content_matches_extension)

    def test_extension_lie_is_caught(self):
        with open(os.path.join(SAMPLES, "panel_label.png"), "rb") as fh:
            result = detect("pretending.csv", fh.read())
        self.assertEqual(result.detected_format, "png")
        self.assertFalse(result.content_matches_extension)

    def test_executable_rejected(self):
        result = process_bytes("evil.csv", b"MZ\x90\x00" + b"\x00" * 100)
        self.assertTrue(result.errors)
        self.assertEqual(result.category, FileCategory.UNSUPPORTED_OR_UNRELATED)

    def test_unsupported_extension_rejected(self):
        result = process_bytes("notes.exe", b"hello")
        self.assertTrue(result.errors)

    def test_empty_file_rejected(self):
        result = process_bytes("empty.csv", b"")
        self.assertTrue(result.errors)


class StructuredImportTests(unittest.TestCase):
    def test_csv(self):
        r = sample("solar_readings.csv")
        self.assertEqual(r.errors, [])
        self.assertEqual(r.category, FileCategory.STRUCTURED_SOLAR_DATASET)
        self.assertEqual(len(r.rows), 24)
        self.assertEqual(r.suggested_mapping["irradiance_w_m2"], "irradiance_w_m2")
        self.assertTrue(r.validation.is_importable)

    def test_tsv_json_xml_markdown(self):
        for name in ("solar_readings.tsv", "solar_readings.json",
                     "solar_readings.xml", "solar_readings.md"):
            with self.subTest(name=name):
                r = sample(name)
                self.assertEqual(r.errors, [], r.errors)
                self.assertGreater(len(r.rows), 0)
                self.assertIn(r.category, (FileCategory.STRUCTURED_SOLAR_DATASET,
                                           FileCategory.TECHNICAL_DOCUMENT))

    def test_xlsx_if_sample_present(self):
        if not os.path.isfile(os.path.join(SAMPLES, "solar_readings.xlsx")):
            self.skipTest("xlsx sample not generated (openpyxl missing)")
        r = sample("solar_readings.xlsx")
        # Either extracted rows, or a clear optional-dependency message.
        self.assertTrue(r.rows or any("openpyxl" in e for e in r.errors))

    def test_api_response(self):
        with open(os.path.join(SAMPLES, "api_response.json"), "rb") as fh:
            r = process_api_response(fh.read(), "application/json")
        self.assertEqual(r.errors, [])
        self.assertGreater(len(r.rows), 0)

    def test_alias_mapping(self):
        mapping = suggest_mapping(["Date Time", "Solar Irradiance (W/m2)",
                                   "Temp", "Power Output", "Notes"])
        self.assertEqual(mapping["Date Time"], "timestamp")
        self.assertEqual(mapping["Solar Irradiance (W/m2)"], "irradiance_w_m2")
        self.assertEqual(mapping["Power Output"], "power_w")
        self.assertNotIn("Notes", mapping)

    def test_parse_number_never_invents(self):
        self.assertEqual(parse_number("950 W/m2"), 950.0)
        self.assertIsNone(parse_number(""))
        self.assertIsNone(parse_number("unknown"))
        self.assertIsNone(parse_number(None))


class DocumentAndImageTests(unittest.TestCase):
    def test_technical_report(self):
        r = sample("technical_report.txt")
        self.assertEqual(r.category, FileCategory.TECHNICAL_DOCUMENT)
        self.assertIn("power_w", r.detected_parameters)
        self.assertEqual(r.detected_parameters["power_w"]["value"], 820.0)

    def test_unrelated_document(self):
        r = sample("unrelated_note.txt")
        self.assertEqual(r.category, FileCategory.UNSUPPORTED_OR_UNRELATED)

    def test_docx(self):
        if not os.path.isfile(os.path.join(SAMPLES, "solar_report.docx")):
            self.skipTest("docx sample not generated")
        r = sample("solar_report.docx")
        self.assertEqual(r.errors, [], r.errors)
        self.assertIn("820", r.text)
        self.assertGreater(len(r.rows), 0)  # measurement table extracted

    def test_pdf_graceful(self):
        if not os.path.isfile(os.path.join(SAMPLES, "solar_report.pdf")):
            self.skipTest("pdf sample not generated")
        r = sample("solar_report.pdf")
        # PyMuPDF/pdfplumber if installed, else the stdlib fallback:
        # either way the bundled sample PDF must extract cleanly.
        self.assertEqual(r.errors, [], r.errors)
        self.assertIn("SolarPulse", r.text)
        self.assertEqual(r.category, FileCategory.TECHNICAL_DOCUMENT)

    def test_image_graceful_without_ocr(self):
        if not os.path.isfile(os.path.join(SAMPLES, "panel_label.png")):
            self.skipTest("png sample not generated")
        r = sample("panel_label.png")
        self.assertEqual(r.errors, [])
        self.assertIn(r.category, (FileCategory.IMAGE_BASED_DOCUMENT,
                                   FileCategory.SOLAR_PANEL_PHOTOGRAPH))
        if not r.text.strip():
            # No OCR available: must say so, and must not invent readings.
            self.assertTrue(any("OCR" in w for w in r.warnings))
            self.assertEqual(r.rows, [])


class VerificationGateTests(unittest.TestCase):
    def test_unverified_rows_refused(self):
        r = sample("solar_readings.csv")
        with self.assertRaises(ValueError):
            verify_and_standardise(r, user_confirmed=False)

    def test_verified_rows_standardised(self):
        r = sample("solar_readings.csv")
        rows, report = verify_and_standardise(r, user_confirmed=True)
        self.assertEqual(len(rows), 24)
        self.assertIsInstance(rows[0]["power_w"], float)
        self.assertTrue(report.is_importable)
        self.assertTrue(r.user_verified)

    def test_photograph_cannot_enter_ml(self):
        r = process_bytes("panel.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 64)
        if r.category is FileCategory.SOLAR_PANEL_PHOTOGRAPH:
            with self.assertRaises(ValueError):
                verify_and_standardise(r, user_confirmed=True)


class AnalyticsAndStorageTests(unittest.TestCase):
    def setUp(self):
        r = sample("solar_readings.csv")
        self.rows, _ = verify_and_standardise(r, user_confirmed=True)

    def test_summary_and_correlation(self):
        summary = analytics.summarise(self.rows)
        self.assertEqual(summary["row_count"], 24)
        self.assertIn("power_w", summary["fields"])
        corr = analytics.correlation(self.rows, "irradiance_w_m2", "power_w")
        self.assertIsNotNone(corr)
        self.assertGreater(corr, 0.9)

    def test_ml_demo(self):
        model = analytics.predict_power(self.rows)
        self.assertTrue(model["ok"], model)
        self.assertGreater(model["test"]["r2"], 0.9)

    def test_ml_refuses_too_few_rows(self):
        model = analytics.predict_power(self.rows[:4])
        self.assertFalse(model["ok"])

    def test_sqlite_roundtrip(self):
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "test.db")
            n = storage.save_to_sqlite(self.rows, db, "solar_readings.csv")
            self.assertEqual(n, 24)
            with sqlite3.connect(db) as conn:
                count = conn.execute(
                    "SELECT COUNT(*) FROM solar_measurements").fetchone()[0]
            self.assertEqual(count, 24)

    def test_mysql_unconfigured_message(self):
        from solarpulse.config import Settings
        with self.assertRaises(RuntimeError) as ctx:
            storage.save_to_mysql(self.rows, settings=Settings())
        self.assertIn(".env", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
