import os
from pathlib import Path
import plistlib
import shutil
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from dotenv import dotenv_values

from bot import setup


class SetupTest(unittest.TestCase):
    def test_first_launch(self):
        previous = os.umask(0o077)
        self.addCleanup(os.umask, previous)
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            root = home / "Project with spaces"
            root.mkdir()
            shutil.copytree(setup.ROOT / "deploy", root / "deploy")
            template = (setup.ROOT / ".env.example").read_text()
            (root / ".env.example").write_text(template)
            with (patch.dict(os.environ, {"HOME": str(home), "PATH": os.environ["PATH"]}, clear=True),
                  patch("builtins.print"), patch("bot.setup.ROOT", root), patch("bot.config.ROOT", root),
                  patch("bot.setup.getpass", return_value="123:fake"),
                  patch("builtins.input", return_value="101,202"),
                  patch("bot.setup.identify", AsyncMock(return_value="testbot"))):
                setup.main()
                setup.main()
            agent = home / "Library/LaunchAgents/local.meow.tg-ytdlp.plist"
            data = plistlib.loads(agent.read_bytes())
            self.assertEqual(data["WorkingDirectory"], str(root))
            self.assertNotIn(b"123:fake", agent.read_bytes())
            self.assertEqual((root / ".env").stat().st_mode & 0o777, 0o600)
            self.assertEqual(dotenv_values(root / ".env")["ALLOWED_USER_IDS"], "101,202")
            self.assertTrue((home / "Yxt download").exists())
