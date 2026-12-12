"""
Unit tests for agm doctor diagnostics.
"""

import io
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from agm import core, doctor


class TestDoctor(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="agm_doc_test_"))
        self.orig_config_dir = core.CONFIG_DIR
        self.orig_profiles_dir = core.PROFILES_DIR
        self.orig_config_file = core.CONFIG_FILE
        self.orig_active_file = core.ACTIVE_PROFILE_FILE

        core.CONFIG_DIR = self.test_dir / ".config" / "agy-accounts"
        core.PROFILES_DIR = core.CONFIG_DIR / "profiles"
        core.CONFIG_FILE = core.CONFIG_DIR / "config.json"
        core.ACTIVE_PROFILE_FILE = core.CONFIG_DIR / "active"
        core.ensure_base_dirs()

    def tearDown(self):
        core.CONFIG_DIR = self.orig_config_dir
        core.PROFILES_DIR = self.orig_profiles_dir
        core.CONFIG_FILE = self.orig_config_file
        core.ACTIVE_PROFILE_FILE = self.orig_active_file
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_run_doctor_checks(self):
        checks = doctor.run_doctor_checks(core)
        self.assertTrue(len(checks) >= 5)
        names = [c.name for c in checks]
        self.assertTrue(any("Antigravity CLI Binary" in n for n in names))
        self.assertTrue(any("Configuration Directory" in n for n in names))

    def test_print_doctor_report(self):
        checks = doctor.run_doctor_checks(core)
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            doctor.print_doctor_report(checks)
            out = fake_out.getvalue()
            self.assertIn("Antigravity System Diagnostics", out)

    def test_doctor_checks_zsh_shell_integration(self):
        mock_home = self.test_dir / "zsh_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        (mock_home / ".zshrc").write_text('agy() {\n  agm run "$@"\n}\n', encoding="utf-8")

        with patch.object(core, "REAL_HOME", mock_home):
            checks = doctor.run_doctor_checks(core)
            shell_check = next(c for c in checks if "Shell Integration" in c.name)
            self.assertTrue(shell_check.passed)
            self.assertIn("Zsh (~/.zshrc)", shell_check.details)

    def test_doctor_checks_shared_shell_env(self):
        mock_home = self.test_dir / "shared_home"
        env_dir = mock_home / ".config" / "shell"
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "env.sh").write_text('agy() {\n  agm run "$@"\n}\n', encoding="utf-8")

        with patch.object(core, "REAL_HOME", mock_home):
            checks = doctor.run_doctor_checks(core)
            shell_check = next(c for c in checks if "Shell Integration" in c.name)
            self.assertTrue(shell_check.passed)
            self.assertIn("Shared Shell", shell_check.details)

    def test_doctor_mentions_init_shell_when_missing(self):
        mock_home = self.test_dir / "empty_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        with patch.object(core, "REAL_HOME", mock_home):
            checks = doctor.run_doctor_checks(core)
            shell_check = next(c for c in checks if "Shell Integration" in c.name)
            if not Path("/etc/profile.d/antigravity-manager.sh").exists():
                self.assertFalse(shell_check.passed)
                self.assertIn("agm init-shell", shell_check.details)

    def test_fix_doctor_issues(self):
        pdir = core.create_profile("fixme")
        tok = pdir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        tok.write_text('{"token": {"refresh_token": "r"}}', encoding="utf-8")
        tok.chmod(0o644)

        ag_cfg = pdir / ".config" / "antigravity"
        shutil.rmtree(ag_cfg)
        ag_cfg.symlink_to(self.test_dir)

        cfg = core.load_config()
        cfg["active_profile"] = "ghost"
        cfg["directory_links"] = {"/nonexistent/path/xyz": "fixme"}
        core.save_config(cfg)
        core.ACTIVE_PROFILE_FILE.unlink()

        actions = doctor.fix_doctor_issues(core)
        self.assertTrue(len(actions) >= 3)
        self.assertEqual(core.load_config()["active_profile"], "fixme")
        self.assertEqual(core.ACTIVE_PROFILE_FILE.read_text().strip(), "fixme")
        self.assertFalse(ag_cfg.is_symlink())
        self.assertTrue(ag_cfg.is_dir())
        self.assertEqual(tok.stat().st_mode & 0o777, 0o600)
        self.assertEqual(core.list_directory_links(), {})


if __name__ == "__main__":
    unittest.main()
