from app.models import ServiceAccess
from app.utils.services import track_access
from app.utils.notifications.delivery import visible_notifications, unread_notifications, serialize_notification
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST, require_http_methods
from app.utils.request import json_login_required


@login_required
@require_http_methods(['GET'])
@track_access(ServiceAccess.NOTIFICATIONS)
def notifications_view(request):
    notifications = [serialize_notification(n) for n in visible_notifications(request.user)]
    return render(request, 'app/notifications.html', {
        'notifications': notifications,
    })


@require_http_methods(['GET'])
@json_login_required
def notifications_api(request):
    # Os alertas pedem só as não lidas; o mural pede todas com ?all=1
    if request.GET.get('all'):
        notifications = visible_notifications(request.user)
    else:
        notifications = unread_notifications(request.user)
    return JsonResponse({'notifications': [serialize_notification(n) for n in notifications]})


@require_POST
@json_login_required
def notification_read_api(request, notification_id):
    # Só marca como lida o que realmente foi entregue a este usuário
    notification = get_object_or_404(visible_notifications(request.user), id=notification_id)
    notification.read_by.add(request.user)
    notification.views += 1
    notification.save(update_fields=['views'])
    return JsonResponse({'status': 'success'})


@require_POST
@json_login_required
def notifications_read_all_api(request):
    request.user.read_notifications.add(*unread_notifications(request.user))
    return JsonResponse({'status': 'success'})
