"""Аудит 22.12.2026: музыка/эффект, застрявшие в «Готовится», закрываются уборщиком."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from cartoon.models import CartoonAudioTrack
from cartoon.tasks import STALE_AUDIO_AFTER, fail_stale_work
from cartoon.tests_render_safety import _Base


class StaleAudioTests(_Base):
    def setUp(self):
        super().setUp()
        user = get_user_model().objects.create_user(email="snd@example.com")
        self.scene = self._scene(self._project(user))

    def _track(self, age):
        tr = CartoonAudioTrack.objects.create(
            scene=self.scene, kind=CartoonAudioTrack.KIND_MUSIC, text="m",
            status=CartoonAudioTrack.STATUS_PENDING, credits_planned=30)
        CartoonAudioTrack.objects.filter(pk=tr.pk).update(created_at=timezone.now() - age)
        return tr

    def test_old_pending_track_fails_fresh_one_stays(self):
        old = self._track(STALE_AUDIO_AFTER + timedelta(minutes=5))
        fresh = self._track(timedelta(minutes=2))
        out = fail_stale_work()
        self.assertEqual(out.get("audio"), 1)
        old.refresh_from_db(); fresh.refresh_from_db()
        self.assertEqual(old.status, CartoonAudioTrack.STATUS_FAILED)
        self.assertEqual(fresh.status, CartoonAudioTrack.STATUS_PENDING)

    def test_pending_track_counts_in_reserve(self):
        from vstudio.reserve import total_reserved

        self._track(timedelta(minutes=1))
        self.assertGreaterEqual(total_reserved(self.scene.project.user), 30)
