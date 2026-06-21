from celery import shared_task
from .services import SyncService
from .utils import HRMServiceClient
from .notifications import NotificationService
    
@shared_task(bind=True, max_retries=3)
def sync_companies_task(self):
    """
    Celery task to sync companies from HRM
    """
    notification_service = NotificationService()
    
    try:
        # Check if HRM is healthy before syncing
        client = HRMServiceClient()
        if not client.check_health():
            # Schedule retry in 30 minutes
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        
        sync_service = SyncService()
        stats = sync_service.sync_companies(triggered_by='celery_schedule')
        
        # Send notification if there were failures
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(
                entity_type='Company',
                stats=stats
            )
        
        return stats
    
    except Exception as e:
        # Send failure notification
        notification_service.notify_sync_failure(
            entity_type='Company',
            error_message=str(e),
            task_id=self.request.id
        )
        
        # Retry with exponential backoff
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))

@shared_task(bind=True, max_retries=3)
def sync_locations_task(self):
    """
    Celery task to sync locations from HRM
    """
    notification_service = NotificationService()
    
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        
        sync_service = SyncService()
        stats = sync_service.sync_locations(triggered_by='celery_schedule')
        
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(
                entity_type='Location',
                stats=stats
            )
        
        return stats
    
    except Exception as e:
        notification_service.notify_sync_failure(
            entity_type='Location',
            error_message=str(e),
            task_id=self.request.id
        )
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))

@shared_task(bind=True, max_retries=3)
def sync_employees_task(self):
    """
    Celery task to sync employees from HRM
    """
    notification_service = NotificationService()
    
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        
        sync_service = SyncService()
        stats = sync_service.sync_employees(triggered_by='celery_schedule')
        
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(
                entity_type='Employee',
                stats=stats
            )
        
        return stats
    
    except Exception as e:
        notification_service.notify_sync_failure(
            entity_type='Employee',
            error_message=str(e),
            task_id=self.request.id
        )
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_all_task(self):
    """
    Celery task to sync all entities (companies, locations, employees)
    This is the main scheduled task that runs daily
    """
    notification_service = NotificationService()
    
    try:
        # Check if HRM is healthy before syncing
        client = HRMServiceClient()
        if not client.check_health():
            # Schedule retry in 30 minutes
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        
        sync_service = SyncService()
        results = sync_service.sync_all(triggered_by='celery_schedule')
        
        # Send comprehensive notification
        notification_service.notify_full_sync_complete(results)
        
        return results
    
    except Exception as e:
        notification_service.notify_sync_failure(
            entity_type='All Entities',
            error_message=str(e),
            task_id=self.request.id
        )
        
        # Retry with exponential backoff (2min, 4min, 8min)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_skills_task(self):
    """Celery task to sync employee skills from HRM into ResourceSkill."""
    notification_service = NotificationService()
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))

        sync_service = SyncService()
        stats = sync_service.sync_skills(triggered_by='celery_schedule')

        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(entity_type='Skill', stats=stats)
        return stats
    except Exception as e:
        notification_service.notify_sync_failure(
            entity_type='Skill', error_message=str(e), task_id=self.request.id)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_pay_rates_task(self):
    """Celery task to sync employee salaries from HRM into ResourceRate."""
    notification_service = NotificationService()
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))

        sync_service = SyncService()
        stats = sync_service.sync_pay_rates(triggered_by='celery_schedule')

        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(entity_type='Pay Rate', stats=stats)
        return stats
    except Exception as e:
        notification_service.notify_sync_failure(
            entity_type='Pay Rate', error_message=str(e), task_id=self.request.id)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_leave_task(self):
    """Celery task to sync approved leave from HRM into ResourceAvailability."""
    notification_service = NotificationService()
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        sync_service = SyncService()
        stats = sync_service.sync_leave(triggered_by='celery_schedule')
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(entity_type='Leave', stats=stats)
        return stats
    except Exception as e:
        notification_service.notify_sync_failure(entity_type='Leave', error_message=str(e), task_id=self.request.id)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_attendance_task(self):
    """Celery task to sync attendance from HRM into ResourceAvailability."""
    notification_service = NotificationService()
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        sync_service = SyncService()
        stats = sync_service.sync_attendance(triggered_by='celery_schedule')
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(entity_type='Attendance', stats=stats)
        return stats
    except Exception as e:
        notification_service.notify_sync_failure(entity_type='Attendance', error_message=str(e), task_id=self.request.id)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task(bind=True, max_retries=3)
def sync_shifts_task(self):
    """Celery task to sync employee shifts from HRM into ResourceShift."""
    notification_service = NotificationService()
    try:
        client = HRMServiceClient()
        if not client.check_health():
            raise self.retry(countdown=1800, exc=Exception("HRM service is down"))
        sync_service = SyncService()
        stats = sync_service.sync_shifts(triggered_by='celery_schedule')
        if stats['failed'] > 0:
            notification_service.notify_partial_sync_failure(entity_type='Shift', stats=stats)
        return stats
    except Exception as e:
        notification_service.notify_sync_failure(entity_type='Shift', error_message=str(e), task_id=self.request.id)
        raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))


@shared_task
def check_hrm_health_task():
    """
    Periodic health check for HRM service
    Sends notification if HRM is down
    """
    notification_service = NotificationService()
    client = HRMServiceClient()
    
    if not client.check_health():
        notification_service.notify_service_down('HRM')
    
    return client.check_health()