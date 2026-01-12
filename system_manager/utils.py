from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

class PrivateUserData:
    def _get_client_ip(request):
        """Get client IP address from request"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
    
class SystemManager:

    @staticmethod
    def _get_content_type(model_name, app_label=None):
        try:
            if app_label:
                return ContentType.objects.get(app_label=app_label.lower(), model=model_name.lower())
            return ContentType.objects.get(model=model_name.lower())
        except ContentType.DoesNotExist:
            raise ValidationError(f"Invalid model: {model_name}")
        except ContentType.MultipleObjectsReturned:
            raise ValidationError(f"Multiple models found for '{model_name}'. Please provide app_label.")