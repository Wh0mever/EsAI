"""Аудит 22.12.2026: довоз опрашивает ролик тем ключом, которым он отправлен,
и считает expired/cancelled концом работы, а не «ещё снимается»."""
from unittest.mock import patch

from ai import recovery
from ai.models import GenerationLog
from ai.tests_genlog import CFG, RecoveryTests


class RecoveryKeyTests(RecoveryTests):
    def test_poll_uses_the_key_the_video_was_sent_with(self):
        self.row.params = {"provider_key_fp": "abc123"}
        self.row.save(update_fields=["params"])
        sent = {**CFG, "api_key": "sk-old-account"}
        with patch("ai.handlers._openrouter_config", return_value=CFG), \
             patch("ai.provider_keys.config_for", return_value=sent) as cfg_for, \
             patch("requests.get", side_effect=self._get("processing")) as get:
            recovery.recover_open_videos()
        cfg_for.assert_called_once_with(None, "abc123")
        self.assertEqual(get.call_args_list[0].kwargs["headers"]["Authorization"], "Bearer sk-old-account")

    def test_expired_job_is_closed_not_polled_forever(self):
        with patch("ai.handlers._openrouter_config", return_value=CFG), \
             patch("requests.get", side_effect=self._get("expired")):
            recovery.recover_open_videos()
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, GenerationLog.STATUS_FAILED)
        self.user.refresh_from_db()
        self.assertEqual(self.user.token_balance, 500)
