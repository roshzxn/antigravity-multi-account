"""
Unit tests for CLI commands and argument handling.
"""

import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from agm import cli, core
from agm.models import ProfileQuota, QuotaBucket, QuotaGroup


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="agm_cli_test_"))
        self.orig_config_dir = core.CONFIG_DIR
        self.orig_profiles_dir = core.PROFILES_DIR
        self.orig_config_file = core.CONFIG_FILE
        self.orig_active_file = core.ACTIVE_PROFILE_FILE
        self.orig_default_token = core.DEFAULT_TOKEN_FILE

        core.CONFIG_DIR = self.test_dir / ".config" / "agy-accounts"
        core.PROFILES_DIR = core.CONFIG_DIR / "profiles"
        core.CONFIG_FILE = core.CONFIG_DIR / "config.json"
        core.ACTIVE_PROFILE_FILE = core.CONFIG_DIR / "active"
        core.DEFAULT_TOKEN_FILE = self.test_dir / "nonexistent_token"
        core.ensure_base_dirs()

    def tearDown(self):
        core.CONFIG_DIR = self.orig_config_dir
        core.PROFILES_DIR = self.orig_profiles_dir
        core.CONFIG_FILE = self.orig_config_file
        core.ACTIVE_PROFILE_FILE = self.orig_active_file
        core.DEFAULT_TOKEN_FILE = self.orig_default_token
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _create_authed_profile(self, name: str, email: str):
        pdir = core.create_profile(name)
        tok = pdir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        tok.write_text(
            json.dumps({"token": {"refresh_token": "ref"}, "id_token_email": email}),
            encoding="utf-8",
        )
        core.update_profile_info(name)
        return pdir

    def test_cli_list_empty(self):
        with patch.object(core, "DEFAULT_TOKEN_FILE", self.test_dir / "nonexistent_token"):
            with patch("sys.stdout", new=io.StringIO()) as fake_out:
                cli.cmd_list(None)
                self.assertIn("No Antigravity accounts", fake_out.getvalue())

    def test_cli_add_no_login(self):
        args = cli.argparse.Namespace(name="personal", copy_from=None, no_login=True)
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_add(args)
            self.assertIn("personal", fake_out.getvalue())

        cfg = core.load_config()
        self.assertIn("personal", cfg["profiles"])

    def test_cli_env(self):
        core.create_profile("tester")
        args = cli.argparse.Namespace(profile="tester")
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_env(args)
            out = fake_out.getvalue()
            self.assertIn('export HOME="', out)
            self.assertIn('export AGM_PROFILE="tester"', out)

    def test_cli_whoami_short(self):
        core.create_profile("tester")
        core.switch_profile("tester")
        args = cli.argparse.Namespace(short=True, global_only=True)
        with patch.dict(cli.os.environ, {}, clear=False):
            cli.os.environ.pop("AGM_PROFILE", None)
            with patch("sys.stdout", new=io.StringIO()) as fake_out:
                cli.cmd_whoami(args)
                self.assertEqual(fake_out.getvalue().strip(), "tester")

    def test_cli_run_executes_target_profile(self):
        # Create unauthenticated profile
        core.create_profile("empty_profile")
        args = cli.argparse.Namespace(profile="empty_profile")
        with patch("agm.core.run_profile_command", return_value=0) as mock_run:
            with self.assertRaises(SystemExit) as cm:
                cli.cmd_run(args, ["-p", "hello"])
            self.assertEqual(cm.exception.code, 0)
            mock_run.assert_called_once_with("empty_profile", ["agy", "-p", "hello"], stream_output=True, use_interceptor=True)

    def test_cli_run_nonexistent_profile_errors(self):
        args = cli.argparse.Namespace(profile="ghost_profile")
        with patch("sys.stderr", new=io.StringIO()) as fake_err:
            with self.assertRaises(SystemExit) as cm:
                cli.cmd_run(args, ["-p", "hello"])
            self.assertEqual(cm.exception.code, 1)
            self.assertIn("Error: Profile 'ghost_profile' does not exist", fake_err.getvalue())

    def test_cli_auth(self):
        core.create_profile("prof_auth")
        args = cli.argparse.Namespace(profile="prof_auth")
        with patch("builtins.input", return_value=""):
            with patch("agm.core.run_profile_command", return_value=0) as mock_run:
                with patch("sys.stdout", new=io.StringIO()):
                    cli.cmd_auth(args)
                mock_run.assert_called_once_with("prof_auth", ["agy"], stream_output=True, use_interceptor=True)

    def test_cli_copy(self):
        core.create_profile("prof_a")
        src_tok = core.get_profile_dir("prof_a") / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        import json
        with open(src_tok, "w") as f:
            json.dump({"token": {"refresh_token": "ref"}, "id_token_email": "copied@test.com"}, f)

        args = cli.argparse.Namespace(src="prof_a", dst="prof_b")
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_copy(args)
            self.assertIn("Copied credentials", fake_out.getvalue())

        cfg = core.load_config()
        self.assertIn("prof_b", cfg["profiles"])
        self.assertEqual(cfg["profiles"]["prof_b"]["email"], "copied@test.com")

    def test_cli_completion(self):
        args = cli.argparse.Namespace(shell="bash", install=False)
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_completion(args)
            self.assertIn("_agm_completions", fake_out.getvalue())
            self.assertIn("_agy_completions", fake_out.getvalue())

    def test_cli_completion_install(self):
        args = cli.argparse.Namespace(shell="bash", install=True)
        with patch("agm.core.install_shell_completions", return_value=(True, "Installed ok")) as mock_install:
            with patch("sys.stdout", new=io.StringIO()) as fake_out:
                cli.cmd_completion(args)
                self.assertIn("Installed ok", fake_out.getvalue())
                mock_install.assert_called_once()

    def test_cli_switch_interactive_with_tab_support(self):
        core.create_profile("target_prof")
        args = cli.argparse.Namespace(profile=None)
        with patch("builtins.input", return_value="target_prof"):
            with patch("agm.cli.setup_readline_completion") as mock_readline:
                with patch("sys.stdout", new=io.StringIO()) as fake_out:
                    cli.cmd_switch(args)
                    mock_readline.assert_called_once()
                    self.assertIn("target_prof", fake_out.getvalue())

    def test_cli_usage_local_no_crash(self):
        self._create_authed_profile("work", "work@test.com")
        core.create_profile("empty_prof")
        args = cli.argparse.Namespace(profile=None, json=False, local=True, cached=False, cache_ttl=300, verbose=False, sort="default")
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_usage(args)
            out = fake_out.getvalue()
            self.assertIn("Local Storage & Activity", out)
            self.assertIn("work@test.com", out)
            self.assertIn("Needs Login", out)
            self.assertIn("Summary:", out)

    def test_cli_usage_live_table_sort_and_verbose(self):
        self._create_authed_profile("low_acct", "low@test.com")
        self._create_authed_profile("high_acct", "high@test.com")
        cfg = core.load_config()
        cfg["active_profile"] = "low_acct"
        core.save_config(cfg)

        def fake_quota(name, timeout=25):
            if name == "low_acct":
                return ProfileQuota(
                    profile="low_acct",
                    status="ok",
                    groups=[QuotaGroup(
                        name="Gemini Models",
                        description="Gemini 4 Hydrogen",
                        buckets=[
                            QuotaBucket(id="g-5h", name="Five Hour Limit Remaining", window="5h", remaining_fraction=0.95),
                            QuotaBucket(id="g-wk", name="Weekly Limit Remaining", window="weekly", remaining_fraction=0.08),
                        ],
                    )],
                )
            return ProfileQuota(
                profile="high_acct",
                status="ok",
                groups=[QuotaGroup(
                    name="Gemini Models",
                    description="Gemini 4 Hydrogen",
                    buckets=[
                        QuotaBucket(id="g-5h", name="Five Hour Limit Remaining", window="5h", remaining_fraction=0.99),
                        QuotaBucket(id="g-wk", name="Weekly Limit Remaining", window="weekly", remaining_fraction=0.88),
                    ],
                )],
            )

        args = cli.argparse.Namespace(profile=None, json=False, local=False, cached=False, cache_ttl=300, verbose=True, sort="quota")
        with patch("agm.core.get_profile_quota", side_effect=fake_quota):
            with patch("sys.stdout", new=io.StringIO()) as fake_out:
                cli.cmd_usage(args)
                out = fake_out.getvalue()
                self.assertIn("Unified Quota & Usage", out)
                self.assertIn("Detailed Account Breakdown", out)
                self.assertIn("Best available quota: @high_acct", out)
                self.assertLess(out.index("high@test.com"), out.index("low@test.com"))

    def test_cli_usage_json_and_single_profile_filter(self):
        self._create_authed_profile("p1", "p1@test.com")
        self._create_authed_profile("p2", "p2@test.com")
        args = cli.argparse.Namespace(profile="p1", json=True, local=True, cached=False, cache_ttl=300, verbose=False, sort="default")
        with patch("sys.stdout", new=io.StringIO()) as fake_out:
            cli.cmd_usage(args)
            payload = json.loads(fake_out.getvalue())
            self.assertEqual(len(payload["profiles"]), 1)
            self.assertEqual(payload["profiles"][0]["profile"], "p1")
            self.assertEqual(payload["summary"]["total_profiles"], 1)

        bad_args = cli.argparse.Namespace(profile="nonexistent", json=False, local=True, cached=False, cache_ttl=300, verbose=False, sort="default")
        with patch("sys.stderr", new=io.StringIO()) as fake_err:
            with self.assertRaises(SystemExit) as cm:
                cli.cmd_usage(bad_args)
            self.assertEqual(cm.exception.code, 1)
            self.assertIn("does not exist", fake_err.getvalue())

    def test_cli_list_with_usage(self):
        self._create_authed_profile("work", "work@test.com")
        fake_q = ProfileQuota(
            profile="work",
            status="ok",
            groups=[QuotaGroup(name="Gemini Models", buckets=[
                QuotaBucket(id="g-5h", name="5h", window="5h", remaining_fraction=0.75),
                QuotaBucket(id="g-wk", name="Weekly", window="weekly", remaining_fraction=0.60),
            ])],
        )
        args = cli.argparse.Namespace(names_only=False, usage=True)
        with patch("agm.core.get_profile_quota", return_value=fake_q):
            with patch("sys.stdout", new=io.StringIO()) as fake_out:
                cli.cmd_list(args)
                out = fake_out.getvalue()
                self.assertIn("5H QUOTA", out)
                self.assertIn("WEEKLY QUOTA", out)
                self.assertIn("75%", out)
                self.assertIn("60%", out)


if __name__ == "__main__":
    unittest.main()
