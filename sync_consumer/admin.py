from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import path, reverse

from .models import SyncState


@admin.register(SyncState)
class SyncStateAdmin(admin.ModelAdmin):
    """
    Sync control panel: per-entity incremental high-water marks, plus one-click
    "Sync now" buttons that pull everything from HRM on demand.
    """

    change_list_template = 'syncstate_changelist.html'

    list_display = ['entity', 'last_synced_at', 'last_full_sync_at', 'updated_at']
    readonly_fields = ['entity', 'last_synced_at', 'last_full_sync_at', 'updated_at']
    ordering = ['entity']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    # ------------------------------------------------------------------
    # Custom URLs for the "Sync now" buttons
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path('sync-now/', self.admin_site.admin_view(self.sync_now),
                 name='sync_consumer_sync_now'),
            path('sync-now-full/', self.admin_site.admin_view(self.sync_now_full),
                 name='sync_consumer_sync_now_full'),
        ]
        return custom + urls

    def sync_now(self, request):
        return self._trigger(request, full=False)

    def sync_now_full(self, request):
        return self._trigger(request, full=True)

    def _trigger(self, request, full):
        """
        Kick off a full-entity sync from HRM.

        Prefers the async Celery task (non-blocking). If the broker is
        unreachable, falls back to running the sync inline so the button still
        works without a worker.
        """
        label = 'full re-sync' if full else 'sync'
        changelist = reverse('admin:sync_consumer_syncstate_changelist')

        from .tasks import sync_all_task
        try:
            sync_all_task.delay(full=full, triggered_by='admin_button')
            self.message_user(
                request,
                f"HRM {label} started in the background. "
                f"Watch progress under Audit → Sync Audit Logs.",
                messages.SUCCESS,
            )
            return redirect(changelist)
        except Exception:
            # Broker down — run inline as a fallback.
            try:
                from .services import SyncService
                results = SyncService().sync_all(triggered_by='admin_button', full=full)
                ok = results.get('overall_success', False)
                self.message_user(
                    request,
                    f"HRM {label} ran inline (no worker available). "
                    f"Overall success: {ok}. See Sync Audit Logs for per-entity detail.",
                    messages.SUCCESS if ok else messages.WARNING,
                )
            except Exception as e:
                self.message_user(request, f"HRM {label} failed: {e}", messages.ERROR)
            return redirect(changelist)
