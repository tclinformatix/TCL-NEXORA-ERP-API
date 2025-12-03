from django.contrib.contenttypes.models import ContentType
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot
from permission_manager.client import HRMPermissionClient

class UserHandler:
    # User type constants
    DJANGO_AUTH = 'DJANGO_AUTH'
    HRM_USER = 'HRM_USER'
    
    def __init__(self,request):
        self.request = request
    
    def get_user_from_request(self):
        """
        Enhanced method to get user from request - handles both HRM and Django auth
        
        Supports middleware setup where:
        - HRM users: request.user = ERPUser(user_data) [from JWT via HRMAuthenticationMiddleware]
        - Django users: request.user = ERPUserModel instance [from session auth]
        - Anonymous: request.user = AnonymousUser
        
        Args:
            request: HTTP request object
            
        Returns:
            User instance (ERPUser, ERPUserModel, EmployeeModelSnapshot) or None
        """
        # Check if request has user attribute
        if not hasattr(self.request, 'user'):
            return None
        
        user = self.request.user
        
        # Check if user is anonymous (not authenticated)
        if hasattr(user, '__class__') and user.__class__.__name__ == 'AnonymousUser':
            return None
        
        # Check authentication status
        if hasattr(user, 'is_authenticated'):
            # Handle both property and method (older Django versions)
            if callable(user.is_authenticated):
                is_auth = user.is_authenticated()
            else:
                is_auth = user.is_authenticated
            
            if not is_auth:
                return None
        
        # At this point, we have an authenticated user
        # Could be ERPUser (from HRM JWT) or ERPUserModel (from Django auth)
        return user
    
    @staticmethod
    def get_user_type(user):
        """
        Determine the type of user
        
        Args:
            user: User instance (ERPUserModel, EmployeeModelSnapshot, or ERPUser)
            
        Returns:
            str: User type constant (DJANGO_AUTH or HRM_USER)
        """
        if user is None:
            return None
        
        # Check if it's an EmployeeModelSnapshot (HRM user from database)
        if hasattr(user, 'employee_id') and hasattr(user, 'employee_full_name') and hasattr(user, 'employee_status'):
            return UserHandler.HRM_USER
        
        # Check if it's ERPUser class (HRM user from JWT - not a model)
        # ERPUser has employee_id but NOT employee_full_name or employee_status
        if hasattr(user, 'employee_id') and not hasattr(user, 'employee_full_name'):
            return UserHandler.HRM_USER
        
        # Check if it's ERPUserModel (Django auth user from database)
        if hasattr(user, 'username') and hasattr(user, 'is_staff'):
            return UserHandler.DJANGO_AUTH
        
        # Fallback: check model name
        model_name = user.__class__.__name__
        if model_name in ['EmployeeModelSnapshot', 'ERPUser']:
            return UserHandler.HRM_USER
        elif model_name == 'ERPUserModel':
            return UserHandler.DJANGO_AUTH
        
        # Default to Django auth
        return UserHandler.DJANGO_AUTH
    
    @staticmethod
    def get_user_display_name(user):
        """
        Get a display name for the user
        
        Args:
            user: User instance
            
        Returns:
            str: Display name for the user
        """
        if user is None:
            return "Anonymous"
        
        user_type = UserHandler.get_user_type(user)
        
        if user_type == UserHandler.HRM_USER:
            # For HRM employees (EmployeeModelSnapshot)
            if hasattr(user, 'employee_full_name'):
                return f"{user.employee_full_name} ({user.employee_id})"
            # For ERPUser instances (from JWT)
            elif hasattr(user, 'employee_id'):
                # ERPUser might have username or email
                if hasattr(user, 'username') and user.username:
                    return f"{user.username} ({user.employee_id})"
                elif hasattr(user, 'email') and user.email:
                    return f"{user.email} ({user.employee_id})"
                else:
                    return f"HRM User ({user.employee_id})"
        
        elif user_type == UserHandler.DJANGO_AUTH:
            # For Django users, use username and email if available
            if hasattr(user, 'email') and user.email:
                return f"{user.username} ({user.email})"
            return user.username
        
        return str(user)
    
    @staticmethod
    def get_user_content_type(user):
        """
        Get the ContentType for the user
        
        Special handling for ERPUser which is not a Django model
        
        Args:
            user: User instance
            
        Returns:
            ContentType instance or None
        """
        if user is None:
            return None
        
        # Special case: ERPUser is not a model, treat as EmployeeModelSnapshot
        if user.__class__.__name__ == 'ERPUser':
            try:
                from snapshot.models import EmployeeModelSnapshot
                return ContentType.objects.get_for_model(EmployeeModelSnapshot)
            except:
                # Fallback to ERPUserModel if EmployeeModelSnapshot not available
                from django.contrib.auth import get_user_model
                return ContentType.objects.get_for_model(get_user_model())
        
        return ContentType.objects.get_for_model(user.__class__)
    
    @staticmethod
    def get_user_id(user):
        """
        Get the ID of the user as a string
        
        Args:
            user: User instance
            
        Returns:
            str: User ID
        """
        if user is None:
            return None
        
        # For ERPUser instances from JWT, use employee_id as the primary identifier
        if hasattr(user, 'employee_id') and not hasattr(user, 'employee_full_name'):
            return str(user.employee_id)
        
        # For database models, use pk
        return str(user.pk)
    
    @staticmethod
    def prepare_user_data(user):
        """
        Prepare all user data needed for audit logging
        
        Args:
            user: User instance
            
        Returns:
            dict: Dictionary containing user_type, user_content_type, user_id, and user_display_name
        """
        if user is None:
            return {
                'user_type': None,
                'user_content_type': None,
                'user_id': None,
                'user_display_name': 'Anonymous'
            }
        
        return {
            'user_type': UserHandler.get_user_type(user),
            'user_content_type': UserHandler.get_user_content_type(user),
            'user_id': UserHandler.get_user_id(user),
            'user_display_name': UserHandler.get_user_display_name(user)
        }
    
    @staticmethod
    def is_HRM_USER(user):
        """
        Check if user is an HRM employee
        
        Args:
            user: User instance
            
        Returns:
            bool: True if HRM employee, False otherwise
        """
        return UserHandler.get_user_type(user) == UserHandler.HRM_USER
    
    @staticmethod
    def get_HRM_user_company(user):
        """
        Get the companies associated with an HRM user
        
        Args:
            user: User instance
            
        Returns:
            List of companies instance or None
        """
        user_permission_companies = []
        user_company = None
        if not UserHandler.is_HRM_USER(user):
            return None
        
        # get user companies
        try:
            hrm_permission = HRMPermissionClient()
            company_ids = hrm_permission.get_user_companies_and_locations(user.username).get('company_ids')
        except:
            company_ids = None
        
        try:
            for _ in company_ids:
                try:
                    comp = CompanyModelSnapShot.objects.get(reference_id=_,reference_source='hrm')
                    if comp.reference_id == user.company_reference_id:
                        user_company = comp
                    user_permission_companies.append(comp)
                except CompanyModelSnapShot.DoesNotExist:
                    continue
        except Exception as e:
            user_permission_companies = []
            user_company = None
        
        return (user_company,user_permission_companies)
    
    @staticmethod
    def get_HRM_user_location(user):
        """
        Get the locations associated with an HRM user
        
        Args:
            user: User instance
            
        Returns:
            List of location instance or None
        """
        user_permission_location = []
        user_location = None
        if not UserHandler.is_HRM_USER(user):
            return None
        
        # get user locations
        try:
            hrm_permission = HRMPermissionClient()
            location_ids = hrm_permission.get_user_companies_and_locations(user.username).get('location_ids')
        except:
            location_ids = None
        
        try:
            for _ in location_ids:
                try:
                    loc = LocationModelSnapshot.objects.get(reference_id=_,reference_source='hrm')
                    if loc.reference_id == user.location_reference_id:
                        user_location = loc
                    user_permission_location.append(loc)
                except LocationModelSnapshot.DoesNotExist:
                    continue
        except Exception as e:
            user_permission_location = []
            user_location = None
        
        return (user_location,user_permission_location)
    
    @staticmethod
    def is_django_auth_user(user):
        """
        Check if user is a Django auth user
        
        Args:
            user: User instance
            
        Returns:
            bool: True if Django auth user, False otherwise
        """
        return UserHandler.get_user_type(user) == UserHandler.DJANGO_AUTH
