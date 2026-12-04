from app.models import Contact, Sector, ServiceAccess, User
from app.forms.contacts import ContactForm
from app.utils.services import track_access
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.views.decorators.http import require_http_methods
from app.utils.request import json_permission_required, parse_json_body, form_errors_response


@login_required
@track_access(ServiceAccess.CONTACTS)
def contacts_view(request):
    can_add = request.user.has_perm('app.add_contact')
    can_change = request.user.has_perm('app.change_contact')
    form = None
    if request.method == 'POST':
        if not can_add:
            raise PermissionDenied
        form = ContactForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Contato cadastrado com sucesso.')
            return redirect('app:contacts')
    elif can_add:
        form = ContactForm()

    contacts = [
        serialize_contact(contact)
        for contact in Contact.objects.select_related('sector', 'user').all()
    ]

    return render(request, 'app/contacts.html', {
        'contacts': contacts,
        'contact_form': form,
        'sectors': list(Sector.objects.values('id', 'name')),
        'users': [
            {'id': user.id, 'name': user.get_full_name() or user.username}
            for user in User.objects.order_by('username')
        ] if can_change else [],
        'can_change_contact': can_change,
        'can_delete_contact': request.user.has_perm('app.delete_contact'),
    })


def serialize_contact(contact):
    return {
        'id': contact.id,
        'user_id': contact.user_id,
        'name': contact.get_display_name(),
        'custom_name': contact.name,
        'number': contact.number or '',
        'sector_id': contact.sector_id,
        'sector': contact.sector.name if contact.sector else '',
        'machine': contact.machine or '',
    }


@require_http_methods(['POST', 'DELETE'])
def contact_update_api(request, contact_id):
    if request.method == 'DELETE':
        return contact_delete(request, contact_id)
    return contact_update(request, contact_id)


@json_permission_required('app.change_contact')
def contact_update(request, contact_id):
    contact = get_object_or_404(Contact.objects.select_related('sector', 'user'), id=contact_id)
    payload = parse_json_body(request)
    if payload is None:
        return JsonResponse({'detail': 'JSON inválido.'}, status=400)

    form = ContactForm(payload, instance=contact)
    if not form.is_valid():
        return form_errors_response(form)

    contact = form.save()
    return JsonResponse({'contact': serialize_contact(contact)})


@json_permission_required('app.delete_contact')
def contact_delete(request, contact_id):
    contact = get_object_or_404(Contact, id=contact_id)
    contact.delete()
    return JsonResponse({'status': 'success'})
