"""
Unit tests for core profile and shadow environment management.
"""

import base64
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from agm import core
from agm.models import TokenStatus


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
        u = core.get_profile_usage("usage_prof")
        self.assertEqual(u["profile"], "usage_prof")
        self.assertIn("total_bytes", u)
        self.assertIn("brain_bytes", u)
        self.assertIn("conversations", u)

        all_u = core.get_all_profiles_usage()
        self.assertTrue(len(all_u) >= 1)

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


if __name__ == "__main__":
    unittest.main()
