from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from apps.accounts.access import owned_buildings

from . import owner_data
from .files import serve_upload
from .forms import OwnerIssueForm
from .models import Announcement, Issue, Repair
from .services import CommunityError, submit_issue


def _visible_announcements(user):
    return Announcement.objects.visible(timezone.now()).filter(building__in=owned_buildings(user))


def _public_repairs(user):
    return Repair.objects.filter(is_public=True, building__in=owned_buildings(user))


def _group_by_building(rows):
    groups: dict[str, list] = {}
    for row in rows:
        groups.setdefault(row.building_name, []).append(row)
    return list(groups.items())


@never_cache
@login_required
def announcements(request):
    queryset = (
        _visible_announcements(request.user)
        .select_related("building")
        .order_by("building__name", "-is_pinned", "-published_at", "-pk")
    )
    rows = [owner_data.owner_announcement(a) for a in queryset]
    context = {"groups": _group_by_building(rows)}
    return render(request, "community/owner/announcement_list.html", context)


@never_cache
@login_required
def announcement_detail(request, pk):
    queryset = _visible_announcements(request.user).select_related("building")
    announcement = get_object_or_404(queryset, pk=pk)
    context = {"announcement": owner_data.owner_announcement(announcement)}
    return render(request, "community/owner/announcement_detail.html", context)


@never_cache
@login_required
def announcement_attachment(request, pk):
    announcement = get_object_or_404(_visible_announcements(request.user), pk=pk)
    if not announcement.attachment:
        raise Http404("Няма такъв файл.")
    return serve_upload(announcement.attachment, download_name=f"announcement-{pk}")


@never_cache
@login_required
def repairs(request):
    queryset = (
        _public_repairs(request.user)
        .select_related("building", "fund")
        .prefetch_related("status_changes")
        .order_by("building__name", "-created_at", "-pk")
    )
    rows = [owner_data.owner_repair(r) for r in queryset]
    context = {"groups": _group_by_building(rows)}
    return render(request, "community/owner/repair_list.html", context)


@never_cache
@login_required
def repair_detail(request, pk):
    queryset = _public_repairs(request.user).select_related("building", "fund")
    repair = get_object_or_404(queryset, pk=pk)
    context = {"repair": owner_data.owner_repair(repair)}
    return render(request, "community/owner/repair_detail.html", context)


def _own_issues(user):
    return Issue.objects.filter(submitted_by=user).select_related(
        "building", "unit__entrance", "repair"
    )


@never_cache
@login_required
def issues(request):
    rows = [owner_data.owner_issue(i) for i in _own_issues(request.user)]
    context = {"issues": rows, "can_submit": owned_buildings(request.user).exists()}
    return render(request, "community/owner/issue_list.html", context)


@never_cache
@login_required
def issue_new(request):
    if not owned_buildings(request.user).exists():
        return render(request, "community/owner/issue_form.html", {"form": None})
    form = OwnerIssueForm(request.user, request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            issue = submit_issue(
                user=request.user,
                unit=data.get("unit"),
                building=data["building"],
                location=data["location"],
                title=data["title"],
                description=data["description"],
                photo=data.get("photo"),
            )
        except CommunityError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Сигналът е изпратен.")
            return redirect("community:issue_detail", pk=issue.pk)
    return render(request, "community/owner/issue_form.html", {"form": form})


@never_cache
@login_required
def issue_detail(request, pk):
    issue = get_object_or_404(_own_issues(request.user), pk=pk)
    context = {"issue": owner_data.owner_issue(issue)}
    return render(request, "community/owner/issue_detail.html", context)


@never_cache
@login_required
def issue_photo(request, pk):
    issue = get_object_or_404(_own_issues(request.user), pk=pk)
    if not issue.photo:
        raise Http404("Няма такъв файл.")
    return serve_upload(issue.photo, download_name=f"issue-{pk}")
