"""
Web Push subscription endpoints (P1 item 12).

    GET    /api/collaboration/push/vapid-public-key/  -> {public_key, configured}
    GET    /api/collaboration/push/subscriptions/     -> caller's subscriptions
    POST   /api/collaboration/push/subscriptions/     -> register/refresh one
    DELETE /api/collaboration/push/subscriptions/     -> remove by endpoint
    DELETE /api/collaboration/push/subscriptions/{id}/

Gated by the same ``notifications.push`` flag as push devices. The public
key endpoint reports ``configured: false`` (with an empty key) when VAPID
is not set up, so the frontend can hide the opt-in instead of failing.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from collaboration.permissions import FLAG_PUSH, FlagEnabled
from collaboration.push import (
    register_web_subscription,
    remove_web_subscription,
    vapid_config,
    web_push_configured,
)


def _serialize(subscription) -> dict:
    return {
        "id": subscription.id,
        "endpoint": subscription.endpoint,
        "is_active": subscription.is_active,
        "user_agent": subscription.user_agent,
        "created_at": subscription.created_at,
        "updated_at": subscription.updated_at,
    }


class VapidPublicKeyView(APIView):
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_PUSH

    def get(self, request):
        return Response({
            "public_key": vapid_config()["public_key"],
            "configured": web_push_configured(),
        })


class WebPushSubscriptionView(APIView):
    permission_classes = [IsAuthenticated, FlagEnabled]
    required_flag = FLAG_PUSH

    def get(self, request):
        from communications.models import WebPushSubscription

        rows = WebPushSubscription.objects.filter(user=request.user)
        return Response([_serialize(row) for row in rows])

    def post(self, request):
        data = request.data or {}
        keys = data.get("keys") or {}
        try:
            subscription = register_web_subscription(
                user=request.user,
                endpoint=data.get("endpoint", ""),
                p256dh=data.get("p256dh") or keys.get("p256dh", ""),
                auth=data.get("auth") or keys.get("auth", ""),
                user_agent=request.headers.get("User-Agent", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(_serialize(subscription),
                        status=status.HTTP_201_CREATED)

    def delete(self, request, pk=None):
        from communications.models import WebPushSubscription

        if pk is not None:
            row = WebPushSubscription.objects.filter(
                pk=pk, user=request.user).first()
            if row is None:
                return Response({"detail": "No such subscription."},
                                status=status.HTTP_404_NOT_FOUND)
            endpoint = row.endpoint
        else:
            endpoint = (request.data or {}).get("endpoint", "")
            if not endpoint:
                return Response(
                    {"detail": "endpoint is required."},
                    status=status.HTTP_400_BAD_REQUEST)
        remove_web_subscription(user=request.user, endpoint=endpoint)
        return Response(status=status.HTTP_204_NO_CONTENT)
