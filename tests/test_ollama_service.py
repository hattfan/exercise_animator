import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from ollama_service import ensure_ollama_server


class OllamaServiceTests(unittest.TestCase):
    @patch("ollama_service.subprocess.Popen")
    @patch("ollama_service._find_ollama_executable")
    @patch("ollama_service._server_is_running", return_value=True)
    def test_keeps_an_already_running_server(self, _running, find_executable, popen):
        self.assertFalse(ensure_ollama_server())
        find_executable.assert_not_called()
        popen.assert_not_called()

    @patch("ollama_service.time.sleep")
    @patch("ollama_service.subprocess.Popen")
    @patch("ollama_service._find_ollama_executable", return_value=Path("ollama.exe"))
    @patch("ollama_service._server_is_running", side_effect=(False, True))
    def test_starts_server_when_needed(
        self,
        _running,
        _find_executable,
        popen,
        _sleep,
    ):
        popen.return_value = Mock()

        self.assertTrue(ensure_ollama_server())

        self.assertEqual(popen.call_args.args[0], ["ollama.exe", "serve"])

    @patch("ollama_service._find_ollama_executable", return_value=None)
    @patch("ollama_service._server_is_running", return_value=False)
    def test_reports_missing_ollama(self, _running, _find_executable):
        with self.assertRaisesRegex(FileNotFoundError, "Could not find Ollama"):
            ensure_ollama_server()


if __name__ == "__main__":
    unittest.main()
