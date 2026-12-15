from django.urls import path
from .views import (
    LowBalanceSeenView,
    CreditNoticeEventView,
    PlanListView, PlanRetrieveView,
    MeSubscriptionView, MeUsageView, MeAddonsView,
    ActivatePlanView, UnsubscribeView, ResumeSubscriptionView,
    TokenBalanceView, TokenPackageListView, TokenPackageValueListView,
    TokenTransactionListView, PendingPaymentView, TokenPurchaseView, CurrencyRateView,
    PublicBonusSettingsView,
)
from payments.crypto.views import CryptoInvoiceStatusView
from payments.gopay.views import GoPayInvoiceCancelView, GoPayInvoiceStatusView
from .exit_discount import (
    ExitDiscountStatusView, ExitDiscountShowView, ExitDiscountClaimView, ExitDiscountDismissView,
)
from .views_history import HistoryView
from .views_money import CreditValueView, DisplayCurrencyView



urlpatterns = [
    path("list/", PlanListView.as_view(), name="plan-list"),
    # Token system (pay-as-you-go). Объявлены ДО "<int:pk>/", чтобы не перехватывались.
    path("balance/", TokenBalanceView.as_view(), name="token-balance"),
    path("balance/low-seen/", LowBalanceSeenView.as_view(), name="token-balance-low-seen"),
    # Напоминания о кредитах: показ / закрытие / кнопка + аналитика (ТЗ 04.12.2026).
    path("balance/notice-event/", CreditNoticeEventView.as_view(), name="credit-notice-event"),
    path("packages/", TokenPackageListView.as_view(), name="token-packages"),
    path("packages/value/", TokenPackageValueListView.as_view(), name="token-packages-value"),
    path("currency-rate/", CurrencyRateView.as_view(), name="currency-rate"),
    # Денежный эквивалент кредитов (ТЗ Fara 03.12.2026): только показ.
    path("credit-value/", CreditValueView.as_view(), name="credit-value"),
    path("display-currency/", DisplayCurrencyView.as_view(), name="display-currency"),
    path("bonus-settings/", PublicBonusSettingsView.as_view(), name="public-bonus-settings"),
    path("transactions/", TokenTransactionListView.as_view(), name="token-transactions"),
    # «История действий» в профиле: за что списались кредиты и что не получилось (Fara 10.12).
    path("history/", HistoryView.as_view(), name="history"),
    path("purchase/", TokenPurchaseView.as_view(), name="token-purchase"),
    # Незавершённая оплата: вернуть человека туда, откуда он ушёл.
    path("purchase/pending/", PendingPaymentView.as_view(), name="token-purchase-pending"),
    # Криптосчёт: экран оплаты опрашивает его, пока идёт перевод.
    path("purchase/crypto/<str:order_id>/", CryptoInvoiceStatusView.as_view(),
         name="token-purchase-crypto-status"),
    # Единый QR (GoPay): экран оплаты опрашивает счёт и может от него отказаться.
    path("purchase/qr/<str:order_id>/", GoPayInvoiceStatusView.as_view(),
         name="token-purchase-qr-status"),
    path("purchase/qr/<str:order_id>/cancel/", GoPayInvoiceCancelView.as_view(),
         name="token-purchase-qr-cancel"),

    # Exit-intent скидка на pricing. Объявлены ДО "<int:pk>/", чтобы не перехватывались.
    path("exit-discount/status/", ExitDiscountStatusView.as_view(), name="exit-discount-status"),
    path("exit-discount/show/", ExitDiscountShowView.as_view(), name="exit-discount-show"),
    path("exit-discount/claim/", ExitDiscountClaimView.as_view(), name="exit-discount-claim"),
    path("exit-discount/dismiss/", ExitDiscountDismissView.as_view(), name="exit-discount-dismiss"),
    path("<int:pk>/", PlanRetrieveView.as_view(), name="plan-detail"),
    path("activate/<int:plan_id>/", ActivatePlanView.as_view(), name="plan-activate"),
    path("me/subscription/", MeSubscriptionView.as_view(), name="me-subscription"),
    path("me/usage/", MeUsageView.as_view(), name="me-usage"),
    path("me/addons/", MeAddonsView.as_view(), name="me-addons"),
    path("me/unsubscribe/", UnsubscribeView.as_view(), name="me-unsubscribe"),
    path("me/resume/", ResumeSubscriptionView.as_view(), name="me-resume"),
]
