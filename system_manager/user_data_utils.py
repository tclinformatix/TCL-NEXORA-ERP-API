from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from snapshot.models import CompanyModelSnapShot
from authentication.user_handler import UserHandler

class UserData:
    def __init__(self,request):
        self.request=request
        self.user_handler=UserHandler(self.request)
    
    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company = user_data.get('user_company')
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise
    