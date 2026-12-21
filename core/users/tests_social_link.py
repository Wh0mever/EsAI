"""Аудит 22.12.2026: соцвход привязывается к существующему аккаунту только по почте,
которую провайдер подтвердил (Facebook-ключи на проде заданы, кнопки нет — но вход
по прямой ссылке жив)."""
from types import SimpleNamespace
from unittest import mock

from allauth.core.exceptions import ImmediateHttpResponse
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from users.adapters import SocialAccountAdapter, _provider_verified_email


def _login(email, verified, provider="facebook", extra=None):
    connect = mock.Mock()
    return SimpleNamespace(
        is_existing=False,
        user=SimpleNamespace(email=email, pk=None),
        account=SimpleNamespace(provider=provider, extra_data=extra or {"email": email}),
        email_addresses=[SimpleNamespace(email=email, verified=verified)],
        connect=connect,
    )


class SocialLinkTests(TestCase):
    def setUp(self):
        self.victim = get_user_model().objects.create_user(email="victim@example.com")
        self.req = RequestFactory().get("/accounts/facebook/login/callback/")

    def _run(self, sl):
        adapter = SocialAccountAdapter()
        with mock.patch("users.adapters.find_block", return_value=None, create=True):
            adapter.pre_social_login(self.req, sl)

    def test_unverified_email_is_not_linked_to_someone_elses_account(self):
        sl = _login("victim@example.com", verified=False)
        with self.assertRaises(ImmediateHttpResponse) as ctx:
            self._run(sl)
        self.assertIn("error=link_failed", ctx.exception.response["Location"])
        sl.connect.assert_not_called()

    def test_verified_email_links_as_before(self):
        sl = _login("Victim@Example.com", verified=True, provider="google")
        self._run(sl)
        sl.connect.assert_called_once()

    def test_google_extra_data_flag_counts_as_verified(self):
        sl = _login("victim@example.com", verified=False, provider="google",
                    extra={"email": "victim@example.com", "email_verified": True})
        self.assertTrue(_provider_verified_email(sl, "victim@example.com"))
