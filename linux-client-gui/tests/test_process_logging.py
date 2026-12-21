import logging
import sys
import tempfile
import unittest
from pathlib import Path

from sentry.process_logging import create_rotating_logger, redirect_process_output


class ProcessLoggingTests(unittest.TestCase):
    def test_rotates_to_one_backup_and_keeps_recent_output(self):
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "sentry-process.log"
            logger = create_rotating_logger(log_path, max_bytes=160, backup_count=1)
            try:
                for index in range(12):
                    logger.info("line-%02d %s", index, "x" * 20)
                for handler in logger.handlers:
                    handler.flush()

                backup_path = log_path.with_suffix(".log.1")
                self.assertTrue(log_path.exists())
                self.assertTrue(backup_path.exists())
                self.assertLessEqual(log_path.stat().st_size, 160)
                self.assertLessEqual(backup_path.stat().st_size, 160)
                self.assertIn("line-11", log_path.read_text(encoding="utf-8"))
                self.assertNotIn("line-00", log_path.read_text(encoding="utf-8"))
            finally:
                for handler in logger.handlers:
                    handler.close()
                    logger.removeHandler(handler)

    def test_rejects_unbounded_or_invalid_rotation_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                create_rotating_logger(Path(directory) / "log", max_bytes=0)
            with self.assertRaises(ValueError):
                create_rotating_logger(Path(directory) / "log", backup_count=-1)

    def test_redirects_stdout_and_stderr_to_the_rotating_log(self):
        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "sentry-process.log"
            logger = create_rotating_logger(log_path)
            old_stdout, old_stderr = sys.stdout, sys.stderr
            try:
                redirect_process_output(logger)
                print("monitor output")
                print("monitor traceback", file=sys.stderr)
                sys.stdout.flush()
                sys.stderr.flush()
            finally:
                sys.stdout, sys.stderr = old_stdout, old_stderr
                for handler in logger.handlers:
                    handler.flush()
                    handler.close()
                    logger.removeHandler(handler)

            contents = log_path.read_text(encoding="utf-8")
            self.assertIn("INFO monitor output", contents)
            self.assertIn("ERROR monitor traceback", contents)


if __name__ == "__main__":
    unittest.main()
