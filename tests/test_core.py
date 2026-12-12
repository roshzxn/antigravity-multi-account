"""
Unit tests for core profile and shadow environment management.
"""

import base64
import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from agm import core, ui
from agm.models import ProfileQuota, QuotaBucket, QuotaGroup, TokenStatus, parse_iso_datetime


class TestCore(unittest.TestCase):
    def setUp(self):
        self.test_dir = Path(tempfile.mkdtemp(prefix="agm_test_"))
        # Patch paths to point inside temp directory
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

    def test_jwt_payload_decode(self):
        payload = {"email": "tester@example.com", "sub": "123456789"}
        payload_b64 = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        token_str = f"header.{payload_b64}.signature"

        decoded = core.decode_jwt_payload(token_str)
        self.assertEqual(decoded.get("email"), "tester@example.com")
        self.assertEqual(decoded.get("sub"), "123456789")

    def test_shadow_home_setup(self):
        profile_dir = self.test_dir / "profile_alpha"
        core.setup_shadow_home(profile_dir)

        self.assertTrue(profile_dir.exists())
        self.assertTrue((profile_dir / ".gemini" / "antigravity-cli").is_dir())
        self.assertTrue((profile_dir / ".config").is_dir())

    def test_profile_lifecycle(self):
        # Create profile
        p_dir = core.create_profile("work")
        self.assertTrue(p_dir.exists())

        cfg = core.load_config()
        self.assertIn("work", cfg["profiles"])

        # Write mock token
        token_file = p_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        mock_payload = {"email": "work@company.com", "sub": "999"}
        mock_b64 = base64.urlsafe_b64encode(json.dumps(mock_payload).encode()).decode().rstrip("=")
        mock_jwt = f"hdr.{mock_b64}.sig"
        mock_data = {
            "token": {"access_token": "mock_tok", "refresh_token": "mock_ref", "expiry": "2099-01-01T00:00:00Z"},
            "id_token": mock_jwt,
        }
        with open(token_file, "w") as f:
            json.dump(mock_data, f)

        # Inspect token
        meta = core.inspect_token_file(token_file)
        self.assertEqual(meta.email, "work@company.com")
        self.assertEqual(meta.status, TokenStatus.ACTIVE_AUTO_REFRESH)
        self.assertTrue(meta.has_refresh)

        # Update info and list
        core.update_profile_info("work")
        profiles = core.list_profiles()
        work_entry = next((p for p in profiles if p["name"] == "work"), None)
        self.assertIsNotNone(work_entry)
        self.assertEqual(work_entry["email"], "work@company.com")

        # Delete profile
        deleted = core.delete_profile("work")
        self.assertTrue(deleted)
        self.assertNotIn("work", core.load_config()["profiles"])

    def test_inspect_token_with_id_token_email(self):
        p_dir = core.create_profile("beta")
        token_file = p_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        mock_data = {
            "token": {"access_token": "mock_tok", "refresh_token": "mock_ref", "expiry": "2099-01-01T00:00:00Z"},
            "auth_method": "consumer",
            "id_token_email": "direct_email@example.com",
        }
        with open(token_file, "w") as f:
            json.dump(mock_data, f)

        meta = core.inspect_token_file(token_file)
        self.assertEqual(meta.email, "direct_email@example.com")
        self.assertEqual(meta.status, TokenStatus.ACTIVE_AUTO_REFRESH)

    def test_keyring_isolation_in_env(self):
        env = core.get_profile_env("test_isolated")
        self.assertEqual(env.get("DBUS_SESSION_BUS_ADDRESS"), "unix:path=/dev/null")
        self.assertEqual(env.get("AGM_PROFILE"), "test_isolated")

    def test_config_antigravity_is_directory_not_symlink(self):
        p_dir = core.create_profile("gamma")
        antigravity_cfg = p_dir / ".config" / "antigravity"
        self.assertTrue(antigravity_cfg.is_dir())
        self.assertFalse(antigravity_cfg.is_symlink())

    def test_active_file_persistence(self):
        core.create_profile("work")
        self.assertTrue(core.switch_profile("work"))
        active = core.ACTIVE_PROFILE_FILE.read_text().strip()
        self.assertEqual(active, "work")

    def test_get_effective_profile_resolution(self):
        # Create default profile with valid token
        default_dir = core.create_profile("default")
        def_tok = default_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        with open(def_tok, "w") as f:
            json.dump({"token": {"refresh_token": "ref"}, "id_token_email": "default@company.com"}, f)

        # 1. Unauthenticated existing profile must NOT redirect to default (so it can authenticate independently)
        core.create_profile("unauth_profile")
        target, redirected, err = core.get_effective_profile("unauth_profile")
        self.assertEqual(target, "unauth_profile")
        self.assertFalse(redirected)
        self.assertIsNone(err)

        # 2. Non-existent profile returns None with clear error message
        target, redirected, err = core.get_effective_profile("ghost_profile")
        self.assertIsNone(target)
        self.assertFalse(redirected)
        self.assertIn("does not exist", err)

        # 3. None or empty requests active/default
        target, redirected, err = core.get_effective_profile(None)
        self.assertEqual(target, "default")
        self.assertFalse(redirected)

    def test_duplicate_account_detection_and_clear(self):
        # Setup profile 1
        p1_dir = core.create_profile("prof_primary")
        p1_tok = p1_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        with open(p1_tok, "w") as f:
            json.dump({"token": {"refresh_token": "ref1"}, "id_token_email": "same@google.com"}, f)
        core.update_profile_info("prof_primary")

        # Setup profile 2 with duplicate email
        p2_dir = core.create_profile("prof_secondary")
        p2_tok = p2_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        with open(p2_tok, "w") as f:
            json.dump({"token": {"refresh_token": "ref2"}, "id_token_email": "SAME@google.com"}, f)
        core.update_profile_info("prof_secondary")

        # Duplicate check must detect collision
        dup = core.check_duplicate_account("prof_secondary")
        self.assertIsNotNone(dup)
        self.assertEqual(dup[0].lower(), "same@google.com")
        self.assertEqual(dup[1], "prof_primary")

        # Clear token must wipe the duplicate
        cleared = core.clear_profile_token("prof_secondary")
        self.assertTrue(cleared)
        self.assertFalse(p2_tok.exists())
        self.assertIsNone(core.check_duplicate_account("prof_secondary"))

    def test_copy_profile_credentials(self):
        src_dir = core.create_profile("src_prof")
        src_tok = src_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        with open(src_tok, "w") as f:
            json.dump({"token": {"refresh_token": "ref"}, "id_token_email": "shared@domain.com"}, f)

        core.create_profile("dst_prof")
        copied = core.copy_profile_credentials("src_prof", "dst_prof")
        self.assertTrue(copied)

        dst_dir = core.get_profile_dir("dst_prof")
        dst_tok = dst_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        self.assertTrue(dst_tok.exists())
        meta = core.inspect_token_file(dst_tok)
        self.assertEqual(meta.email, "shared@domain.com")

    def test_completion_scripts_and_installation(self):
        bash_script = core.get_bash_completion_script()
        self.assertIn("_agm_completions", bash_script)
        self.assertIn("_agy_completions", bash_script)
        self.assertIn("complete -F _agy_completions agy", bash_script)

        zsh_script = core.get_zsh_completion_script()
        self.assertIn("compdef _agm agm agy-multi", zsh_script)

        # Test installing shell completions
        mock_home = self.test_dir / "user_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        bashrc = mock_home / ".bashrc"
        bashrc.write_text("# existing bashrc\n")

        with unittest.mock.patch.object(core, "REAL_HOME", mock_home):
            success, msg = core.install_shell_completions("bash")
            self.assertTrue(success)
            content = bashrc.read_text()
            self.assertIn("# Antigravity Multi-Account Completion", content)
            self.assertIn("_agm_completions", content)

            # Verify legacy markerless block gets replaced cleanly without leaving duplicates
            bashrc.write_text(
                "# pre\n# Antigravity Multi-Account Completion\nold_func()\ncomplete -F _agy_completions agy\n# post\n",
                encoding="utf-8",
            )
            success2, _ = core.install_shell_completions("bash")
            self.assertTrue(success2)
            content2 = bashrc.read_text(encoding="utf-8")
            self.assertNotIn("old_func()", content2)
            self.assertIn("# post", content2)
            self.assertEqual(content2.count("# Antigravity Multi-Account Completion"), 1)

    def test_rename_and_clean_profiles(self):
        core.create_profile("renameme")
        renamed, msg = core.rename_profile("renameme", "renamed_ok")
        self.assertTrue(renamed)
        cfg = core.load_config()
        self.assertIn("renamed_ok", cfg["profiles"])
        self.assertNotIn("renameme", cfg["profiles"])

        # Test clean cache
        res = core.clean_profile_cache("renamed_ok")
        self.assertIn("files_removed", res)

    def test_directory_linking_and_resolution(self):
        core.create_profile("work_prof")
        proj_dir = self.test_dir / "my_project"
        sub_dir = proj_dir / "src" / "deep"
        sub_dir.mkdir(parents=True, exist_ok=True)

        # 1. Link directory
        success, msg = core.link_directory(proj_dir, "work_prof")
        self.assertTrue(success)
        links = core.list_directory_links()
        self.assertIn(str(proj_dir.resolve()), links)
        self.assertEqual(links[str(proj_dir.resolve())], "work_prof")

        # 2. Resolve directory and subdirectories
        resolved = core.resolve_directory_profile(proj_dir)
        self.assertEqual(resolved, "work_prof")
        sub_resolved = core.resolve_directory_profile(sub_dir)
        self.assertEqual(sub_resolved, "work_prof")

        # 3. .agmrc resolution
        other_dir = self.test_dir / "other_project"
        other_dir.mkdir(parents=True, exist_ok=True)
        (other_dir / ".agmrc").write_text("work_prof\n")
        self.assertEqual(core.resolve_directory_profile(other_dir), "work_prof")

        # 4. Unlink directory
        unlinked, _ = core.unlink_directory(proj_dir)
        self.assertTrue(unlinked)
        self.assertIsNone(core.resolve_directory_profile(proj_dir))

    def test_profile_git_identity_override(self):
        core.create_profile("git_user")
        success, _ = core.set_profile_config("git_user", "git.name", "Arun Roshan (Work)")
        self.assertTrue(success)
        success, _ = core.set_profile_config("git_user", "git.email", "work@company.com")
        self.assertTrue(success)

        self.assertEqual(core.get_profile_config("git_user", "git_name"), "Arun Roshan (Work)")
        self.assertEqual(core.get_profile_config("git_user", "git_email"), "work@company.com")

        gitconfig = core.get_profile_dir("git_user") / ".gitconfig"
        self.assertTrue(gitconfig.is_file())
        self.assertFalse(gitconfig.is_symlink())
        content = gitconfig.read_text(encoding="utf-8")
        self.assertIn("name = Arun Roshan (Work)", content)
        self.assertIn("email = work@company.com", content)

    def test_profile_usage_stats(self):
        core.create_profile("usage_prof")
        prof_dir = core.get_profile_dir("usage_prof")
        cli_dir = prof_dir / ".gemini" / "antigravity-cli"
        (cli_dir / "history.jsonl").write_text('{"prompt":"one"}\n{"prompt":"two"}\n', encoding="utf-8")
        (cli_dir / "log").mkdir(parents=True, exist_ok=True)
        (cli_dir / "log" / "cli-1.log").write_text("log data", encoding="utf-8")
        db_path = cli_dir / "conversation_summaries.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY)")
        conn.execute("INSERT INTO conversation_summaries VALUES ('c1')")
        conn.execute("INSERT INTO conversation_summaries VALUES ('c2')")
        conn.commit()
        conn.close()

        u = core.get_profile_usage("usage_prof")
        self.assertEqual(u["profile"], "usage_prof")
        self.assertIn("total_bytes", u)
        self.assertIn("brain_bytes", u)
        self.assertIn("cache_bytes", u)
        self.assertEqual(u["conversations"], 2)
        self.assertEqual(u["prompts"], 2)
        self.assertGreater(u["cache_bytes"], 0)

        all_u = core.get_all_profiles_usage()
        self.assertTrue(len(all_u) >= 1)

    def test_parse_agy_usage_output_success_and_omitempty(self):
        sample_payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "description": "Tier info",
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "description": "Gemini 4 Hydrogen",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.084,
                                    "reset_time": "2026-12-13T15:27:53Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    # remaining_fraction omitted by Go omitempty when 0.0
                                    "reset_time": "2026-12-11T00:06:10Z",
                                },
                            ],
                        }
                    ],
                },
            },
        }
        noisy_stdout = "\x1b[2KFetching...\n" + json.dumps(sample_payload)
        q = core.parse_agy_usage_output("rosh", noisy_stdout, "", 0)
        self.assertEqual(q.status, "ok")
        self.assertEqual(len(q.groups), 1)
        self.assertEqual(q.groups[0].get_bucket("weekly").remaining_percent, 8.4)
        self.assertEqual(q.groups[0].get_bucket("5h").remaining_fraction, 0.0)
        self.assertEqual(q.groups[0].get_bucket("5h").remaining_percent, 0.0)

    def test_parse_agy_usage_output_errors(self):
        q_login = core.parse_agy_usage_output("p1", "", "Error: Please sign in to view account usage.", 1)
        self.assertEqual(q_login.status, "needs_login")

        q_inelig = core.parse_agy_usage_output(
            "p2",
            "",
            "Error: Eligibility check failed: Your current account is not eligible for Antigravity.",
            1,
        )
        self.assertEqual(q_inelig.status, "ineligible")

        q_err = core.parse_agy_usage_output("p1", "", "Error: Network unreachable", 1)
        self.assertEqual(q_err.status, "error")
        self.assertEqual(q_err.error, "Network unreachable")

    def test_get_profile_quota_shortcuts_and_no_last_used_mutation(self):
        # Missing token skips subprocess
        core.create_profile("no_tok")
        with patch("agm.core.subprocess.run") as mock_run:
            q_missing = core.get_profile_quota("no_tok")
            self.assertEqual(q_missing.status, "needs_login")
            mock_run.assert_not_called()

        # Expired token without refresh skips subprocess
        exp_dir = core.create_profile("exp_tok")
        exp_tok_file = exp_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        exp_tok_file.write_text(
            json.dumps({"token": {"access_token": "a", "expiry": "2020-01-01T00:00:00Z"}, "id_token_email": "e@x.com"}),
            encoding="utf-8",
        )
        with patch("agm.core.subprocess.run") as mock_run:
            q_exp = core.get_profile_quota("exp_tok")
            self.assertEqual(q_exp.status, "expired")
            mock_run.assert_not_called()

        # Valid token invokes agy usage --json and preserves last_used=None
        ok_dir = core.create_profile("ok_tok")
        ok_tok_file = ok_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        ok_tok_file.write_text(
            json.dumps({"token": {"refresh_token": "r"}, "id_token_email": "ok@x.com"}),
            encoding="utf-8",
        )
        fake_stdout = json.dumps({
            "status": "SUCCESS",
            "command": {"data": {"groups": [{"name": "Gemini", "buckets": [{"id": "g-5h", "name": "5h", "window": "5h", "remaining_fraction": 0.9}]}]}},
        })
        with patch("agm.core.shutil.which", return_value="/usr/local/bin/agy"):
            with patch("agm.core.subprocess.run") as mock_run:
                mock_run.return_value = subprocess.CompletedProcess(["agy", "usage", "--json"], 0, stdout=fake_stdout, stderr="")
                q_ok = core.get_profile_quota("ok_tok")
                self.assertEqual(q_ok.status, "ok")
                self.assertEqual(q_ok.min_fraction("5h"), 0.9)
                self.assertIsNone(core.load_config()["profiles"]["ok_tok"]["last_used"])

                mock_run.side_effect = subprocess.TimeoutExpired(["agy", "usage", "--json"], 5)
                q_to = core.get_profile_quota("ok_tok", timeout=5)
                self.assertEqual(q_to.status, "timeout")

    def test_get_all_profiles_usage_details_cache_and_recommendation(self):
        with patch.object(core, "DEFAULT_TOKEN_FILE", self.test_dir / "nonexistent_default_token"):
            for pname, email in [("alpha", "a@test.com"), ("beta", "b@test.com")]:
                pdir = core.create_profile(pname)
                tok = pdir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
                tok.write_text(json.dumps({"token": {"refresh_token": "r"}, "id_token_email": email}), encoding="utf-8")
            core.create_profile("gamma")  # unauthenticated
            cfg = core.load_config()
            cfg["active_profile"] = "alpha"
            core.save_config(cfg)

            def fake_quota(name, timeout=25):
                if name == "alpha":
                    return ProfileQuota(
                        profile="alpha",
                        status="ok",
                        fetched_at=core._utc_now_iso(),
                        groups=[QuotaGroup(name="Gemini Models", buckets=[
                            QuotaBucket(id="g-5h", name="5h", window="5h", remaining_fraction=0.99),
                            QuotaBucket(id="g-wk", name="Weekly", window="weekly", remaining_fraction=0.08),
                        ])],
                    )
                if name == "beta":
                    return ProfileQuota(
                        profile="beta",
                        status="ok",
                        fetched_at=core._utc_now_iso(),
                        groups=[QuotaGroup(name="Gemini Models", buckets=[
                            QuotaBucket(id="g-5h", name="5h", window="5h", remaining_fraction=0.95),
                            QuotaBucket(id="g-wk", name="Weekly", window="weekly", remaining_fraction=0.85),
                        ])],
                    )
                return ProfileQuota(profile=name, status="needs_login", error="No OAuth token")

            with patch("agm.core.get_profile_quota", side_effect=fake_quota) as mock_q:
                report = core.get_all_profiles_usage_details(include_quota=True)
                self.assertEqual(report["summary"]["total_profiles"], 3)
                self.assertEqual(report["summary"]["quota_ok_profiles"], 2)
                self.assertEqual(report["summary"]["needs_login_profiles"], 1)
                self.assertEqual(report["summary"]["recommended_profile"]["profile"], "beta")
                self.assertEqual(mock_q.call_count, 3)

            # Second call with use_cache=True should serve alpha & beta from cache without calling get_profile_quota for them
            with patch("agm.core.get_profile_quota", side_effect=fake_quota) as mock_q_cached:
                cached_report = core.get_all_profiles_usage_details(include_quota=True, use_cache=True, cache_ttl=300)
                alpha_entry = next(e for e in cached_report["profiles"] if e["profile"] == "alpha")
                self.assertTrue(alpha_entry["quota"].from_cache)
                # gamma has no token so it didn't get a fetched_at timestamp; only uncached entries re-run
                self.assertEqual(mock_q_cached.call_count, 1)

    def test_ui_quota_formatting_helpers(self):
        dt = parse_iso_datetime("2026-12-13T15:27:53.123456789Z")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.year, 2026)

        now = datetime.datetime(2026, 12, 11, 0, 0, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(ui.format_duration_until("2026-12-13T15:27:53Z", now=now), "2d 15h")
        self.assertEqual(ui.format_duration_until("2026-12-11T04:58:10Z", now=now), "4h 58m")
        self.assertEqual(ui.format_duration_until("2026-12-10T23:59:00Z", now=now), "now")
        self.assertEqual(ui.format_relative_age("2026-12-10T23:55:00Z", now=now), "5m ago")

        with patch("agm.ui.is_color_enabled", return_value=False):
            cell = ui.format_quota_cell(0.5, width=6)
            self.assertIn("███░░░", cell)
            self.assertIn("50%", cell)

    def test_export_and_import_profiles(self):
        core.create_profile("exp_prof")
        archive_path = self.test_dir / "backup.agm"

        # Export with encryption
        exported, msg = core.export_profiles(archive_path, passphrase="secret_password")
        self.assertTrue(exported)
        self.assertTrue(archive_path.is_file())

        # Wrong passphrase fails
        bad_import, err = core.import_profiles(archive_path, passphrase="wrong_pass")
        self.assertFalse(bad_import)

        # Correct passphrase succeeds
        ok_import, ok_msg = core.import_profiles(archive_path, passphrase="secret_password")
        self.assertTrue(ok_import)

    def test_export_import_salt_with_newlines(self):
        core.create_profile("salt_prof")
        archive_path = self.test_dir / "newline_salt.agm"
        with patch("agm.core.os.urandom", return_value=b"\n" * 16):
            exported, _ = core.export_profiles(archive_path, passphrase="secret_password")
            self.assertTrue(exported)

        ok_import, msg = core.import_profiles(archive_path, passphrase="secret_password")
        self.assertTrue(ok_import, msg)

    def test_get_effective_profile_respects_agm_profile_env(self):
        with patch.object(core, "DEFAULT_TOKEN_FILE", self.test_dir / "nonexistent_default_token"):
            core.create_profile("default")
            core.create_profile("pinned")
            proj_dir = self.test_dir / "linked_proj"
            proj_dir.mkdir(parents=True, exist_ok=True)
            core.link_directory(proj_dir, "default")

            with patch.dict(os.environ, {"AGM_PROFILE": "pinned"}, clear=False):
                with patch("pathlib.Path.cwd", return_value=proj_dir):
                    target, redirected, err = core.get_effective_profile(None)
                    self.assertEqual(target, "pinned")
                    self.assertFalse(redirected)
                    self.assertIsNone(err)

            with patch.dict(os.environ, {"AGM_PROFILE": "deleted_prof"}, clear=False):
                with patch("pathlib.Path.cwd", return_value=proj_dir):
                    target, _, _ = core.get_effective_profile(None)
                    self.assertEqual(target, "default")

    def test_rename_and_delete_cleanup_links_and_cache(self):
        core.create_profile("alpha")
        proj_dir = self.test_dir / "repo_a"
        proj_dir.mkdir(parents=True, exist_ok=True)
        core.link_directory(proj_dir, "alpha")
        core.save_usage_cache({"profiles": {"alpha": {"profile": "alpha", "status": "ok"}}})

        ok, _ = core.rename_profile("alpha", "beta")
        self.assertTrue(ok)
        self.assertEqual(core.list_directory_links()[str(proj_dir.resolve())], "beta")
        cache = core.load_usage_cache()["profiles"]
        self.assertNotIn("alpha", cache)
        self.assertIn("beta", cache)
        self.assertEqual(cache["beta"]["profile"], "beta")

        self.assertTrue(core.delete_profile("beta"))
        self.assertEqual(core.list_directory_links(), {})
        self.assertNotIn("beta", core.load_usage_cache()["profiles"])

    def test_unset_profile_config_restores_gitconfig_symlink(self):
        mock_home = self.test_dir / "real_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        real_git = mock_home / ".gitconfig"
        real_git.write_text("[user]\n    name = Real User\n", encoding="utf-8")

        with patch.object(core, "REAL_HOME", mock_home):
            core.create_profile("cfg_prof")
            core.set_profile_config("cfg_prof", "git.name", "Work User")
            core.set_profile_config("cfg_prof", "git.email", "work@co.com")
            prof_git = core.get_profile_dir("cfg_prof") / ".gitconfig"
            self.assertFalse(prof_git.is_symlink())

            ok1, _ = core.unset_profile_config("cfg_prof", "git.name")
            ok2, _ = core.unset_profile_config("cfg_prof", "git.email")
            self.assertTrue(ok1 and ok2)
            self.assertIsNone(core.get_profile_config("cfg_prof", "git.name"))
            self.assertTrue(prof_git.is_symlink())

    def test_pool_candidate_profiles_quota_ranking(self):
        with patch.object(core, "DEFAULT_TOKEN_FILE", self.test_dir / "nonexistent_default_token"):
            for pname, email in [
                ("exhausted", "ex@test.com"),
                ("low", "low@test.com"),
                ("high", "high@test.com"),
                ("unmeasured", "un@test.com"),
            ]:
                pdir = core.create_profile(pname)
                tok = pdir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
                tok.write_text(json.dumps({"token": {"refresh_token": "r"}, "id_token_email": email}), encoding="utf-8")

            def fake_quota(name, timeout=25):
                if name == "exhausted":
                    return ProfileQuota(
                        profile=name,
                        status="ok",
                        groups=[QuotaGroup(name="G", buckets=[QuotaBucket(id="w", name="w", window="weekly", remaining_fraction=0.0)])],
                    )
                if name == "low":
                    return ProfileQuota(
                        profile=name,
                        status="ok",
                        groups=[QuotaGroup(name="G", buckets=[QuotaBucket(id="w", name="w", window="weekly", remaining_fraction=0.2)])],
                    )
                if name == "high":
                    return ProfileQuota(
                        profile=name,
                        status="ok",
                        groups=[QuotaGroup(name="G", buckets=[QuotaBucket(id="w", name="w", window="weekly", remaining_fraction=0.9)])],
                    )
                return ProfileQuota(profile=name, status="timeout", error="Timed out")

            with patch("agm.core.get_profile_quota", side_effect=fake_quota):
                candidates = core.get_pool_candidate_profiles(use_cache=False, use_quota_ranking=True)
                names = [c["profile"] for c in candidates]
                self.assertEqual(names, ["high", "low", "unmeasured"])

    def test_install_shell_completions_fish(self):
        mock_home = self.test_dir / "fish_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        with patch.object(core, "REAL_HOME", mock_home):
            success, msg = core.install_shell_completions("fish")
            self.assertTrue(success, msg)
            fish_file = mock_home / ".config" / "fish" / "completions" / "agm.fish"
            self.assertTrue(fish_file.is_file())
            self.assertIn("complete -c agm", fish_file.read_text(encoding="utf-8"))

    def test_install_shell_integration_bash_zsh_and_shared_env(self):
        mock_home = self.test_dir / "shell_home"
        mock_home.mkdir(parents=True, exist_ok=True)
        bashrc = mock_home / ".bashrc"
        bashrc.write_text("# user bashrc\n", encoding="utf-8")

        with patch.object(core, "REAL_HOME", mock_home):
            ok, msg = core.install_shell_integration("bash")
            self.assertTrue(ok, msg)
            content = bashrc.read_text(encoding="utf-8")
            self.assertIn("# Antigravity Multi-Account Integration", content)
            self.assertIn("agy()", content)
            self.assertIn("# Antigravity Multi-Account Completion", content)

            # If shared env.sh defines agy(), wrapper is not duplicated in a fresh .zshrc
            shared_dir = mock_home / ".config" / "shell"
            shared_dir.mkdir(parents=True, exist_ok=True)
            (shared_dir / "env.sh").write_text("agy() { agm run \"$@\"; }\n", encoding="utf-8")
            zshrc = mock_home / ".zshrc"
            zshrc.write_text("# user zshrc\n", encoding="utf-8")
            ok_z, _ = core.install_shell_integration("zsh")
            self.assertTrue(ok_z)
            z_content = zshrc.read_text(encoding="utf-8")
            self.assertNotIn("# Antigravity Multi-Account Integration", z_content)
            self.assertIn("compdef _agm", z_content)

    def test_deb_and_apt_repo_build_scripts(self):
        if not shutil.which("dpkg-deb") or not shutil.which("dpkg-scanpackages"):
            self.skipTest("dpkg-deb / dpkg-scanpackages not installed")

        repo_root = Path(__file__).resolve().parent.parent
        deb_out = self.test_dir / "deb_out"
        apt_out = self.test_dir / "apt_out"

        build_res = subprocess.run(
            [str(repo_root / "packaging" / "deb" / "build_deb.sh"), "--out-dir", str(deb_out)],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Built package:", build_res.stdout)
        debs = list(deb_out.glob("antigravity-manager_*_all.deb"))
        self.assertEqual(len(debs), 1)

        info = subprocess.run(["dpkg-deb", "-I", str(debs[0])], capture_output=True, text=True, check=True).stdout
        self.assertIn("Package: antigravity-manager", info)
        contents = subprocess.run(["dpkg-deb", "-c", str(debs[0])], capture_output=True, text=True, check=True).stdout
        self.assertIn("./usr/bin/agm", contents)
        self.assertIn("./usr/share/antigravity-manager/completions/agm.bash", contents)
        self.assertIn("./etc/profile.d/antigravity-manager.sh", contents)

        subprocess.run(
            [str(repo_root / "packaging" / "deb" / "build_apt_repo.sh"), "--deb-dir", str(deb_out), "--repo-dir", str(apt_out)],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue((apt_out / "dists" / "stable" / "main" / "binary-all" / "Packages.gz").is_file())
        release_text = (apt_out / "dists" / "stable" / "Release").read_text(encoding="utf-8")
        self.assertIn("SHA256:", release_text)
        self.assertIn("Packages.gz", release_text)
        self.assertTrue((apt_out / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
